"""Build the establishments family: care homes and registered beds per council (Stage 11).

Offline: reads a CQC "care directory with filters" monthly file provided by hand
(`pipeline/raw/cqc-provided/<edition>/`, the S38 provided-files route — CQC's monthly URL is
dated, so the file is downloaded by a person, checked for embedded metadata and committed with
checksums) and writes `<out_root>/snapshots/<snapshot>/establishments/`:

- `care-homes.json`: per English council, active care homes and their registered beds, located
  by the file's own latitude/longitude and assigned point-in-polygon on the full-resolution BFE
  council boundaries (EPSG:27700, the stores edition, ADR-0020). Rows without coordinates are
  rejects with reasons, never dropped silently. England only: CIW (Wales), the Care Inspectorate
  (Scotland) and RQIA (NI) wait on licence and file verification (B83) and are listed as not
  covered.

Column names are found from candidates and recorded (the S35 pattern), never assumed. A count
of registered care homes and beds is a register fact, not an occupancy figure (stated with the
figures). Deterministic: same inputs, same output bytes.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import numpy as np
import shapely
from pyproj import Transformer

logger = logging.getLogger(__name__)

FAMILY = "establishments"
OGL = "Open Government Licence v3.0"
CQC_ATTRIBUTION = "Contains information from the Care Quality Commission, licensed under the Open Government Licence v3.0."
NAME_CANDIDATES = ("location name", "name")
POSTCODE_CANDIDATES = ("location postal code", "postcode", "location postcode")
LAT_CANDIDATES = ("location latitude", "latitude")
LON_CANDIDATES = ("location longitude", "longitude")
CARE_HOME_CANDIDATES = ("care home?", "carehome?", "care home")
BEDS_CANDIDATES = ("care homes beds", "care home beds", "beds")


class EstablishmentsBuildError(RuntimeError):
    """The care directory inputs are missing or do not have the expected shape."""


@dataclass(frozen=True)
class EstablishmentsInputs:
    provided_dir: Path        # pipeline/raw/cqc-provided/<edition>/
    bfe_dir: Path             # pipeline/raw/ons-lad-boundaries/<edition>/
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json


def _first(names: list[str], candidates: tuple[str, ...]) -> str | None:
    lower = {n.strip().lower(): n for n in names}
    for c in candidates:
        if c in lower:
            return lower[c]
    return None


def read_care_homes(path: Path) -> dict:
    """Active care homes from the directory CSV: name, lat/lon, beds; columns as found."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        used = {
            "name": _first(header, NAME_CANDIDATES),
            "postcode": _first(header, POSTCODE_CANDIDATES),
            "lat": _first(header, LAT_CANDIDATES),
            "lon": _first(header, LON_CANDIDATES),
            "careHome": _first(header, CARE_HOME_CANDIDATES),
            "beds": _first(header, BEDS_CANDIDATES),
        }
        missing = [k for k, v in used.items() if v is None and k != "postcode"]
        if missing:
            raise EstablishmentsBuildError(f"{path.name}: header lacks columns for {missing}; header {header[:12]}…")
        idx = {k: header.index(v) for k, v in used.items() if v is not None}
        rows: list[dict] = []
        total = not_care_home = 0
        rejects: dict[str, int] = {}
        for row in reader:
            total += 1
            if row[idx["careHome"]].strip().upper() != "Y":
                not_care_home += 1
                continue
            lat_s, lon_s = row[idx["lat"]].strip(), row[idx["lon"]].strip()
            if not lat_s or not lon_s:
                rejects["no_coordinates"] = rejects.get("no_coordinates", 0) + 1
                continue
            try:
                lat, lon = float(lat_s), float(lon_s)
            except ValueError:
                rejects["bad_coordinates"] = rejects.get("bad_coordinates", 0) + 1
                continue
            beds_s = row[idx["beds"]].strip()
            beds = int(float(beds_s)) if beds_s else 0
            rows.append({"lat": lat, "lon": lon, "beds": beds})
    return {"schema": {"file": path.name, "fieldsUsed": used, "rows": total,
                       "notCareHome": not_care_home, "careHomes": len(rows), "rejects": rejects},
            "homes": rows}


def assign_councils(homes: list[dict], codes: list[str], geoms: np.ndarray) -> tuple[list[str | None], int]:
    """Each home's council by point-in-polygon in EPSG:27700; None = in no council."""
    if not homes:
        return [], 0
    to_bng = Transformer.from_crs(4326, 27700, always_xy=True)
    x, y = to_bng.transform(np.array([h["lon"] for h in homes]), np.array([h["lat"] for h in homes]))
    pts = shapely.points(np.column_stack([x, y]))
    shapely.prepare(geoms)
    tree = shapely.STRtree(geoms)
    pt_idx, poly_idx = tree.query(pts)
    hit = shapely.intersects(geoms[poly_idx], pts[pt_idx])
    council: list[str | None] = [None] * len(homes)
    for i, j in zip(pt_idx[hit], poly_idx[hit], strict=True):
        council[int(i)] = codes[int(j)]
    return council, sum(1 for c in council if c is None)


def build_establishments(snapshot: str, inputs: EstablishmentsInputs, out_root: Path, reports_dir: Path,
                         schema_dir: Path) -> list[Path]:
    """Write the establishments family for `snapshot`; returns the files written."""
    from foodscope_pipeline.sources.ons_lad import read_bfe
    from foodscope_pipeline.sources.provided import load_provided

    csv_path, provided_entry = load_provided(inputs.provided_dir, "cqc.care_directory")
    if not (provided_entry.get("receivedAt") or provided_entry.get("retrievedAt")):
        raise EstablishmentsBuildError(f"{inputs.provided_dir}/index.json: cqc.care_directory needs receivedAt")
    data = read_care_homes(csv_path)
    bfe_path, _ = load_provided(inputs.bfe_dir, "ons.lad25_bfe")
    councils = read_bfe(bfe_path)
    assigned, unlocated = assign_councils(data["homes"], councils.codes, councils.geoms)

    lad = json.loads(inputs.lad_indicators.read_text(encoding="utf-8"))
    nation = {c["code"]: c["nation"] for c in lad["councils"]}
    english = sorted(code for code, n in nation.items() if n == "England")
    rows = {code: {"code": code, "careHomes": 0, "beds": 0} for code in english}
    outside_england = 0
    for home, code in zip(data["homes"], assigned, strict=True):
        if code is None:
            continue
        if code not in rows:
            # A CQC location landing in Wales or Scotland is a border or coordinate artefact:
            # counted and reported, never silently kept.
            outside_england += 1
            continue
        rows[code]["careHomes"] += 1
        rows[code]["beds"] += home["beds"]

    doc = {
        "schemaVersion": 1,
        "snapshot": snapshot,
        "register": "CQC care directory with filters",
        "edition": provided_entry.get("edition") or csv_path.parent.name,
        "totals": {
            "careHomes": data["schema"]["careHomes"],
            "located": data["schema"]["careHomes"] - unlocated - outside_england,
            "unlocated": unlocated,
            "outsideEngland": outside_england,
            "beds": sum(r["beds"] for r in rows.values()),
        },
        "councils": [rows[code] for code in english],
        "notCovered": {
            "nations": ["Scotland", "Wales", "Northern Ireland"],
            "reason": ("CQC registers England. CIW (Wales), the Care Inspectorate (Scotland) and RQIA "
                       "(Northern Ireland) wait on licence and file verification (B83)."),
        },
    }
    schema = json.loads((schema_dir / "establishments-care.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema, format_checker=jsonschema.FormatChecker())

    out_dir = out_root / "snapshots" / snapshot / FAMILY
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=True) + "\n"
    filename = "care-homes.json"
    (out_dir / filename).write_text(text, encoding="utf-8")

    sidecar = {
        "id": "establishments.care_homes",
        "title": "Registered care homes and beds per English council (CQC care directory)",
        "role": "statistical",
        "path": f"snapshots/{snapshot}/{FAMILY}/{filename}",
        "format": "json",
        "schemaId": "establishments-care",
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "bytes": len(text.encode("utf-8")),
        "sourceIds": ["S44"],
        "referencePeriod": f"CQC care directory edition {doc['edition']}",
        "coverage": "England (CQC's register); Scotland, Wales and Northern Ireland listed as not covered",
        "provenance": "derived",
        "licence": OGL,
        "attribution": CQC_ATTRIBUTION,
        "expectedCadence": "monthly",
        "retrieval": {
            "method": ("Provided file (the monthly CQC URL is dated): downloaded by a person, committed "
                       "with checksums, care homes located by the file's own coordinates and assigned "
                       "point-in-polygon on the BFE boundaries (EPSG:27700, ADR-0020)."),
            "source": f"{provided_entry.get('url', 'provided by hand')} (sha256 {provided_entry['sha256'][:12]}…)",
            "retrievedAt": provided_entry.get("receivedAt") or provided_entry.get("retrievedAt"),
            "notes": ("Registered care homes and beds — register facts, not occupancy. Rows without "
                      "coordinates are rejects with reasons, reported in the QA file."),
        },
    }
    manifest_schema = json.loads((schema_dir / "manifest.schema.json").read_text(encoding="utf-8"))
    dataset_schema = {"$schema": manifest_schema["$schema"], "definitions": manifest_schema["definitions"],
                      "$ref": "#/definitions/Dataset"}
    jsonschema.validate(sidecar, dataset_schema, format_checker=jsonschema.FormatChecker())
    prov = out_dir / "care-homes.provenance.json"
    prov.write_text(json.dumps(sidecar, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reports_dir.mkdir(parents=True, exist_ok=True)
    qa = {"snapshot": snapshot, "directory": data["schema"], "totals": doc["totals"],
          "spotChecks": "Recount one council's care homes and beds by filtering the provided CSV by hand"}
    report = reports_dir / f"establishments-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("establishments build %s: %d care homes, %d located", snapshot,
                data["schema"]["careHomes"], doc["totals"]["located"])
    return [out_dir / filename, prov, report]


__all__ = ["EstablishmentsBuildError", "EstablishmentsInputs", "assign_councils", "build_establishments",
           "read_care_homes"]

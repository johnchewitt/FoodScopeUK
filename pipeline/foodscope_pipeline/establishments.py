"""Build the establishments family: registered care homes per council or county (Stage 11).

Offline: reads the care-home rows of a CQC register file provided by hand
(`pipeline/raw/cqc-provided/<edition>/`) and writes `<out_root>/snapshots/<snapshot>/establishments/`:

- `care-homes.json`: for England, the care homes in each **register authority**. CQC publishes two
  files, and they support different geographies, so the document says which one it was built from
  (`basis`):

  - `register_authority` — the CQC directory (`cqc.directory_care_homes`), which names the local
    authority responsible for social care and has no coordinates. In two-tier areas that is the
    **county**: a shire district such as Great Yarmouth has no figure of its own, only Norfolk's.
    Names are matched exactly to ONS's list (S18, MYE2), which also gives each county's districts.
  - `coordinates` — the monthly care directory with filters (`cqc.care_directory`), located by its
    own latitude and longitude, point-in-polygon on the full-resolution BFE council boundaries
    (EPSG:27700, ADR-0020): every row is one council.

  Homes with no authority (or no coordinates) are counted and reported, never placed by guesswork.
  Beds are `null` when the file does not record them, never zero.

- **Dual registrations.** Some homes are registered by two companies at once ("jointly responsible",
  in CQC's words), so the register lists them twice. Registrations with the same name and postcode
  but different providers count as one home; both totals are published.

England only: CIW (Wales), the Care Inspectorate (Scotland) and RQIA (Northern Ireland) wait on
licence and file verification (B83). Register facts, not occupancy. Deterministic.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema
import numpy as np
import shapely
from pyproj import Transformer

from foodscope_pipeline.sources.cqc_directory import NURSING, is_care_home, service_types
from foodscope_pipeline.sources.ons_mye import read_counties

logger = logging.getLogger(__name__)

FAMILY = "establishments"
OGL = "Open Government Licence v3.0"
CQC_ATTRIBUTION = "Contains information from the Care Quality Commission, licensed under the Open Government Licence v3.0."
ONS_ATTRIBUTION = "Source: Office for National Statistics licensed under the Open Government Licence v3.0."
DIRECTORY_ID = "cqc.directory_care_homes"
FILTERS_ID = "cqc.care_directory"
# The care directory with filters has not been received yet: its columns are found from candidates.
NAME_CANDIDATES = ("location name", "name")
POSTCODE_CANDIDATES = ("location postal code", "postcode", "location postcode")
LAT_CANDIDATES = ("location latitude", "latitude")
LON_CANDIDATES = ("location longitude", "longitude")
CARE_HOME_CANDIDATES = ("care home?", "carehome?", "care home")
BEDS_CANDIDATES = ("care homes beds", "care home beds", "beds")
PROVIDER_CANDIDATES = ("provider name",)
NURSING_CANDIDATES = ("service type - care home service with nursing",)
# Not an authority: the register's own markers for a location without one.
NO_AUTHORITY = ("", "Unspecified")


class EstablishmentsBuildError(RuntimeError):
    """The care directory inputs are missing or do not have the expected shape."""


@dataclass(frozen=True)
class EstablishmentsInputs:
    provided_dir: Path        # pipeline/raw/cqc-provided/<edition>/
    bfe_dir: Path             # pipeline/raw/ons-lad-boundaries/<edition>/ (coordinates basis)
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json
    mye_workbook: Path | None = None  # pipeline/raw/ons/<snapshot>/mye25tablesuk.xlsx (register basis)


@dataclass
class Home:
    """One registration, or one home once dual registrations are merged."""

    name: str
    postcode: str
    provider: str
    nursing: bool | None
    beds: int | None = None
    authority: str | None = None
    lat: float | None = None
    lon: float | None = None
    registrations: int = field(default=1)


def _first(names: list[str], candidates: tuple[str, ...]) -> str | None:
    lower = {n.strip().lower(): n for n in names}
    for c in candidates:
        if c in lower:
            return lower[c]
    return None


def read_directory_homes(path: Path) -> dict:
    """The care-home rows of the CQC directory extract (sources/cqc_directory.py)."""
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    homes = []
    for r in rows:
        types = service_types(r["Service types"])
        if not is_care_home(types):
            raise EstablishmentsBuildError(f"{path.name}: {r['Name']} is not a care home")
        authority = r["Local authority"].strip()
        homes.append(Home(name=r["Name"], postcode=r["Postcode"], provider=r["Provider name"],
                          nursing=NURSING in types, authority=None if authority in NO_AUTHORITY else authority))
    return {"homes": homes, "schema": {"file": path.name, "rows": len(rows), "rejects": {},
                                       "fieldsUsed": {"name": "Name", "postcode": "Postcode",
                                                      "careHome": "Service types", "nursing": "Service types",
                                                      "provider": "Provider name", "authority": "Local authority",
                                                      "beds": None, "lat": None, "lon": None}}}


def read_care_homes(path: Path) -> dict:
    """Active care homes from the care directory with filters: name, lat/lon, beds; columns as found."""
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
            "provider": _first(header, PROVIDER_CANDIDATES),
            "nursing": _first(header, NURSING_CANDIDATES),
        }
        missing = [k for k, v in used.items() if v is None and k not in ("postcode", "provider", "nursing")]
        if missing:
            raise EstablishmentsBuildError(f"{path.name}: header lacks columns for {missing}; header {header[:12]}…")
        idx = {k: header.index(v) for k, v in used.items() if v is not None}
        homes: list[Home] = []
        total = not_care_home = 0
        rejects: dict[str, int] = {}

        def reject(reason: str) -> None:
            rejects[reason] = rejects.get(reason, 0) + 1

        for row in reader:
            total += 1
            if row[idx["careHome"]].strip().upper() != "Y":
                not_care_home += 1
                continue
            beds_s = row[idx["beds"]].strip()
            home = Home(
                name=row[idx["name"]].strip(),
                postcode=row[idx["postcode"]].strip() if "postcode" in idx else "",
                provider=row[idx["provider"]].strip() if "provider" in idx else "",
                nursing=row[idx["nursing"]].strip().upper() == "Y" if "nursing" in idx else None,
                # A blank is not a zero: the register does not say how many beds there are.
                beds=int(float(beds_s)) if beds_s else None,
            )
            lat_s, lon_s = row[idx["lat"]].strip(), row[idx["lon"]].strip()
            if not lat_s or not lon_s:
                reject("no_coordinates")
            else:
                try:
                    home.lat, home.lon = float(lat_s), float(lon_s)
                except ValueError:
                    reject("bad_coordinates")
            homes.append(home)
    return {"schema": {"file": path.name, "fieldsUsed": used, "rows": total,
                       "notCareHome": not_care_home, "careHomes": len(homes), "rejects": rejects},
            "homes": homes}


def merge_dual_registrations(homes: list[Home]) -> tuple[list[Home], int]:
    """One entry per home, and how many registrations were merged into another.

    Same name and postcode with different providers is a dual registration. The same provider
    listing the same name twice at a postcode is two homes (e.g. 200 and 202 of one street).
    """
    groups: dict[tuple[str, str], list[Home]] = defaultdict(list)
    out: list[Home] = []
    for h in homes:
        name = re.sub(r"[^a-z0-9]+", " ", h.name.lower()).strip()
        postcode = re.sub(r"\s+", "", h.postcode.upper())
        if not name or not postcode or not h.provider:
            out.append(h)  # nothing to recognise a dual registration by
        else:
            groups[(name, postcode)].append(h)
    merged = 0
    for group in groups.values():
        authorities = {h.authority for h in group if h.authority}
        if len(group) == 1 or len({h.provider for h in group}) < len(group) or len(authorities) > 1:
            out.extend(group)
            continue
        beds = [h.beds for h in group if h.beds is not None]
        nursing = [h.nursing for h in group if h.nursing is not None]
        located = next((h for h in group if h.lat is not None), group[0])
        out.append(Home(name=group[0].name, postcode=group[0].postcode, provider=group[0].provider,
                        nursing=any(nursing) if nursing else None, beds=max(beds) if beds else None,
                        authority=next(iter(authorities), None), lat=located.lat, lon=located.lon,
                        registrations=len(group)))
        merged += len(group) - 1
    return out, merged


def assign_councils(homes: list[Home], codes: list[str], geoms: np.ndarray) -> list[str | None]:
    """Each home's council by point-in-polygon in EPSG:27700; None = no coordinates or in no council."""
    council: list[str | None] = [None] * len(homes)
    placed = [i for i, h in enumerate(homes) if h.lat is not None and h.lon is not None]
    if not placed:
        return council
    to_bng = Transformer.from_crs(4326, 27700, always_xy=True)
    x, y = to_bng.transform(np.array([homes[i].lon for i in placed]), np.array([homes[i].lat for i in placed]))
    pts = shapely.points(np.column_stack([x, y]))
    shapely.prepare(geoms)
    tree = shapely.STRtree(geoms)
    pt_idx, poly_idx = tree.query(pts)
    hit = shapely.intersects(geoms[poly_idx], pts[pt_idx])
    for i, j in zip(pt_idx[hit], poly_idx[hit], strict=True):
        council[placed[int(i)]] = codes[int(j)]
    return council


def _authorities(english: dict[str, dict], workbook: Path) -> list[dict]:
    """CQC's local authorities: single-tier councils, and counties with their districts (ONS MYE2)."""
    counties = read_counties(workbook)
    in_county = {d for c in counties for d in c.districts}
    strangers = in_county - set(english)
    if strangers:
        raise EstablishmentsBuildError(f"county districts absent from lad-indicators: {sorted(strangers)[:5]}")
    shire = {code for code in english if code.startswith("E07")}
    if shire != in_county:
        raise EstablishmentsBuildError(f"districts without a county: {sorted(shire ^ in_county)[:5]}")
    out = [{"code": c.code, "name": c.name, "tier": "county", "population": c.population,
            "councils": sorted(c.districts)} for c in counties]
    out += [{"code": code, "name": c["name"], "tier": "council", "population": c["population"], "councils": [code]}
            for code, c in english.items() if code not in in_county]
    return sorted(out, key=lambda a: a["code"])


def build_establishments(snapshot: str, inputs: EstablishmentsInputs, out_root: Path, reports_dir: Path,
                         schema_dir: Path) -> list[Path]:
    """Write the establishments family for `snapshot`; returns the files written."""
    from foodscope_pipeline.sources.ons_lad import read_bfe
    from foodscope_pipeline.sources.provided import load_provided

    index_path = inputs.provided_dir / "index.json"
    if not index_path.is_file():
        raise EstablishmentsBuildError(f"{index_path}: missing; a CQC file is provided by hand (maintenance §3)")
    ids = {e["id"] for e in json.loads(index_path.read_text(encoding="utf-8"))["files"]}
    # The care directory with filters locates each home, so it is preferred when both are present.
    basis = "coordinates" if FILTERS_ID in ids else "register_authority"
    csv_path, entry = load_provided(inputs.provided_dir, FILTERS_ID if basis == "coordinates" else DIRECTORY_ID)
    received = entry.get("receivedAt") or entry.get("retrievedAt")
    if not received:
        raise EstablishmentsBuildError(f"{index_path}: {entry['id']} needs receivedAt")

    lad = json.loads(inputs.lad_indicators.read_text(encoding="utf-8"))
    english = {c["code"]: c for c in lad["councils"] if c["nation"] == "England"}
    outside_england = 0
    if basis == "coordinates":
        data = read_care_homes(csv_path)
        homes, dual = merge_dual_registrations(data["homes"])
        bfe_path, _ = load_provided(inputs.bfe_dir, "ons.lad25_bfe")
        councils = read_bfe(bfe_path)
        placed = assign_councils(homes, councils.codes, councils.geoms)
        authorities = [{"code": code, "name": c["name"], "tier": "council", "population": c.get("population"),
                        "councils": [code]} for code, c in sorted(english.items())]
        known = {a["code"] for a in authorities}
        # A CQC location landing in Wales or Scotland is a border or coordinate artefact.
        outside_england = sum(1 for p in placed if p is not None and p not in known)
        register = "CQC care directory with filters"
    else:
        if inputs.mye_workbook is None:
            raise EstablishmentsBuildError("the CQC directory needs ONS MYE2 (counties and their districts)")
        data = read_directory_homes(csv_path)
        homes, dual = merge_dual_registrations(data["homes"])
        authorities = _authorities(english, inputs.mye_workbook)
        by_name = {a["name"]: a["code"] for a in authorities}
        unknown = sorted({h.authority for h in homes if h.authority and h.authority not in by_name})
        if unknown:
            raise EstablishmentsBuildError(f"register authorities absent from ONS's list: {unknown}")
        placed = [by_name[h.authority] if h.authority else None for h in homes]
        register = "CQC directory"

    has_beds = data["schema"]["fieldsUsed"]["beds"] is not None
    has_nursing = any(h.nursing is not None for h in homes)
    rows = {a["code"]: {**a, "careHomes": 0, "registrations": 0, "nursing": 0 if has_nursing else None,
                        "beds": 0 if has_beds else None} for a in authorities}
    beds_unknown = 0
    for home, code in zip(homes, placed, strict=True):
        if code is None or code not in rows:
            continue
        row = rows[code]
        row["careHomes"] += 1
        row["registrations"] += home.registrations
        if has_nursing and home.nursing:
            row["nursing"] += 1
        if has_beds:
            if home.beds is None:
                beds_unknown += 1
            else:
                row["beds"] += home.beds

    assigned = sum(r["careHomes"] for r in rows.values())
    unassigned = sum(1 for p in placed if p is None)
    if assigned + unassigned + outside_england != len(homes) or len(homes) + dual != len(data["homes"]):
        raise EstablishmentsBuildError("care-home accounting does not reconcile")
    doc = {
        "schemaVersion": 1,
        "snapshot": snapshot,
        "register": register,
        "edition": entry.get("edition") or csv_path.parent.name,
        "basis": basis,
        "totals": {
            "registrations": len(data["homes"]),
            "dualRegistrations": dual,
            "careHomes": len(homes),
            "assigned": assigned,
            "unassigned": unassigned,
            "outsideEngland": outside_england,
            "nursing": sum(1 for h in homes if h.nursing) if has_nursing else None,
            "beds": sum(r["beds"] for r in rows.values()) if has_beds else None,
            "bedsUnknown": beds_unknown if has_beds else None,
            "population": sum(r["population"] for r in rows.values() if r["population"]),
        },
        "authorities": [rows[a["code"]] for a in authorities],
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

    place = ("matched by the register's local authority name to ONS's council and county list (S18, MYE2); in "
             "two-tier areas the register names the county, so districts have no figure of their own"
             if basis == "register_authority" else
             "located by the file's own coordinates and assigned point-in-polygon on the BFE boundaries "
             "(EPSG:27700, ADR-0020)")
    sidecar = {
        "id": "establishments.care_homes",
        "title": f"Registered care homes in England by {'council or county' if basis == 'register_authority' else 'council'} ({register})",
        "role": "statistical",
        "path": f"snapshots/{snapshot}/{FAMILY}/{filename}",
        "format": "json",
        "schemaId": "establishments-care",
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "bytes": len(text.encode("utf-8")),
        "sourceIds": ["S44", "S18"] if basis == "register_authority" else ["S44", "S14", "S18"],
        "referencePeriod": f"{register}, edition {doc['edition']}; residents mid-2025",
        "coverage": "England (CQC's register); Scotland, Wales and Northern Ireland listed as not covered",
        "provenance": "derived",
        "licence": OGL,
        "attribution": f"{CQC_ATTRIBUTION} {ONS_ATTRIBUTION}",
        "expectedCadence": "monthly",
        "retrieval": {
            "method": f"Provided file, committed with checksums; care homes {place}.",
            "source": f"{entry.get('publisherUrl') or entry.get('url', 'provided by hand')} (sha256 "
                      f"{entry.get('received', entry)['sha256'][:12]}…)",
            "retrievedAt": received,
            "notes": ("Register facts, not occupancy. A home registered by two providers counts once. "
                      f"{unassigned} homes have no {'authority' if basis == 'register_authority' else 'usable location'} "
                      "in the file and are in no council's figure."
                      + ("" if has_beds else " This file does not record beds.")),
        },
    }
    manifest_schema = json.loads((schema_dir / "manifest.schema.json").read_text(encoding="utf-8"))
    dataset_schema = {"$schema": manifest_schema["$schema"], "definitions": manifest_schema["definitions"],
                      "$ref": "#/definitions/Dataset"}
    jsonschema.validate(sidecar, dataset_schema, format_checker=jsonschema.FormatChecker())
    prov = out_dir / "care-homes.provenance.json"
    prov.write_text(json.dumps(sidecar, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reports_dir.mkdir(parents=True, exist_ok=True)
    qa = {"snapshot": snapshot, "basis": basis, "directory": data["schema"], "totals": doc["totals"],
          "unassignedHomes": sorted(f"{h.name}, {h.postcode}" for h, p in zip(homes, placed, strict=True) if p is None),
          "authoritiesWithoutHomes": [r["name"] for r in doc["authorities"] if r["careHomes"] == 0],
          "spotChecks": "Filter the provided CSV by local authority and service type and count by hand"}
    report = reports_dir / f"establishments-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("establishments build %s (%s): %d homes, %d assigned", snapshot, basis, len(homes), assigned)
    return [out_dir / filename, prov, report]


__all__ = ["EstablishmentsBuildError", "EstablishmentsInputs", "Home", "assign_councils", "build_establishments",
           "merge_dual_registrations", "read_care_homes", "read_directory_homes"]

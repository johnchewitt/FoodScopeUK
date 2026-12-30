"""Build the hazard family: flood exposure per council (Release 2, Stage 11; ADR-0029).

Offline: reads an Environment Agency flood extent file the online step cached (`fetch-hazards`,
S43 RoFRS first), the published UK small areas (the scenario family's closure inputs: every
small area's population-weighted centroid in EPSG:27700, S15–S18) and the published council
list, and writes `<out_root>/snapshots/<snapshot>/hazard/`:

- `flood-exposure.json`: per English council, the small areas and Census population whose
  population-weighted centroid falls in an extent of each risk band, plus the band values as
  found in the data. A centroid in more than one band is summarised under the most severe and
  counted (`multiBand`), never twice. Scotland, Wales and Northern Ireland are listed as not
  covered — RoFRS is an England product — never zero-padded.

Centroid-in-extent is a stated approximation (the centroid stands for the area, as the Scenario
Lab's distances do); the method travels with every figure. The per-council display extents for
the map wait for size evidence (B82). Deterministic: same inputs, same output bytes.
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

logger = logging.getLogger(__name__)

FAMILY = "hazard"
OGL = "Open Government Licence v3.0"
EA_ATTRIBUTION = "© Environment Agency copyright and/or database right 2026. All rights reserved."
# RoFRS bands from most to least severe; the data's own values are recorded and must be a subset.
BAND_ORDER = ("High", "Medium", "Low", "Very Low")
BAND_FIELD_CANDIDATES = ("prob_4band", "risk_band", "risk")
BATCH_FEATURES = 100_000


class HazardsBuildError(RuntimeError):
    """The hazard inputs are missing or do not reconcile."""


@dataclass(frozen=True)
class HazardsInputs:
    raw_folder: Path          # pipeline/raw/ea/<snapshot>/
    scenario_dir: Path        # public/data/snapshots/<scenario>/scenario/
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json
    extent_file: Path | None = None  # overrides the committed data file (online-step processing)


def read_small_areas(scenario_dir: Path) -> dict:
    """Every GB small area's code, BNG centroid, population and council, from the closure inputs."""
    path = scenario_dir / "closure-gb.json"
    if not path.is_file():
        raise HazardsBuildError(f"{path}: missing (the scenario family publishes the UK small areas)")
    doc = json.loads(path.read_text(encoding="utf-8"))
    a = doc["areas"]
    councils = doc["councils"]
    return {
        "code": list(a["code"]),
        "x": np.asarray(a["x"], dtype=float),
        "y": np.asarray(a["y"], dtype=float),
        "population": np.asarray(a["population"], dtype=np.int64),
        "council": [councils[i] for i in a["council"]],
    }


def band_areas(vector_path: str, x: np.ndarray, y: np.ndarray,
               band_candidates: tuple[str, ...] = BAND_FIELD_CANDIDATES, batch: int = BATCH_FEATURES) -> dict:
    """Each centroid's most severe band (None = in no extent), read from the extents in batches.

    The national RoFRS file is far larger than memory allows for, so polygons are read `batch` at a
    time and tested against an index of the centroids. Returns the band field and values found, the
    severest band per centroid, how many centroids fell in several bands and the null geometries.
    """
    import pyogrio

    layers = [str(name) for name, _ in pyogrio.list_layers(vector_path)]
    if len(layers) != 1:
        raise HazardsBuildError(f"{vector_path}: expected one layer, found {layers}")
    info = pyogrio.read_info(vector_path, layer=layers[0], force_feature_count=True)
    if "27700" not in str(info["crs"]):
        raise HazardsBuildError(f"{vector_path}: CRS is {info['crs']}, expected EPSG:27700")
    fields = [str(n) for n in info["fields"]]
    lower = {f.lower(): f for f in fields}
    band_field = next((lower[c.lower()] for c in band_candidates if c.lower() in lower), None)
    if band_field is None:
        raise HazardsBuildError(f"{vector_path}: no band field among {band_candidates}; fields {fields}")

    tree = shapely.STRtree(shapely.points(np.column_stack([x, y])))
    in_band = {b: np.zeros(len(x), dtype=bool) for b in BAND_ORDER}
    present: set[str] = set()
    features, done, null_geometries = int(info["features"]), 0, 0
    while done < features:
        _, _, wkb, (bands,) = pyogrio.raw.read(vector_path, layer=layers[0], columns=[band_field],
                                               skip_features=done, max_features=batch)
        if len(wkb) == 0:
            raise HazardsBuildError(f"{vector_path}: read stalled at {done} of {features} features")
        geoms = shapely.from_wkb(wkb)
        labels = np.array([str(b) for b in bands], dtype=object)
        unknown = sorted(set(labels) - set(BAND_ORDER))
        if unknown:
            raise HazardsBuildError(
                f"{vector_path}: band values not in {BAND_ORDER}: {unknown} (field {band_field})")
        null_geometries += int(shapely.is_missing(geoms).sum())
        present.update(labels[~shapely.is_missing(geoms)])
        poly_idx, pt_idx = tree.query(geoms, predicate="intersects")
        for band in set(labels[poly_idx]):
            in_band[band][pt_idx[labels[poly_idx] == band]] = True
        done += len(wkb)

    severest: list[str | None] = [None] * len(x)
    for band in reversed(BAND_ORDER):  # least severe first, so the most severe is written last
        for i in np.flatnonzero(in_band[band]):
            severest[i] = band
    multi = int((sum(m.astype(np.int64) for m in in_band.values()) > 1).sum())
    return {"bandField": band_field, "bands": [b for b in BAND_ORDER if b in present], "severest": severest,
            "multiBand": multi, "features": features, "nullGeometries": null_geometries}


def derive_area_bands(vector_path: str, scenario_dir: Path) -> tuple[bytes, dict]:
    """The committed derivation for a file too large to commit: `code,band` per flagged small area."""
    areas = read_small_areas(scenario_dir)
    found = band_areas(vector_path, areas["x"], areas["y"])
    flagged = sorted((c, b) for c, b in zip(areas["code"], found["severest"], strict=True) if b is not None)
    body = "code,band\n" + "".join(f"{c},{b}\n" for c, b in flagged)
    return body.encode("utf-8"), {k: v for k, v in found.items() if k != "severest"}


def _read_area_bands(path: Path, codes: list[str]) -> list[str | None]:
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        if next(reader) != ["code", "band"]:
            raise HazardsBuildError(f"{path.name}: unexpected header")
        band_of = dict(reader)
    strangers = set(band_of) - set(codes)
    if strangers or set(band_of.values()) - set(BAND_ORDER):
        raise HazardsBuildError(f"{path.name}: areas or bands not recognised: {sorted(strangers)[:5]}")
    return [band_of.get(c) for c in codes]


def build_hazards(snapshot: str, inputs: HazardsInputs, out_root: Path, reports_dir: Path,
                  schema_dir: Path) -> list[Path]:
    """Write the hazard family for `snapshot`; returns the files written."""
    index_path = inputs.raw_folder / "index.json"
    if not index_path.is_file():
        raise HazardsBuildError(f"{index_path}: missing; run fetch-hazards (GitHub Actions, gate G22) first")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    entries = {e["id"]: e for e in index["files"]}
    areas = read_small_areas(inputs.scenario_dir)
    if inputs.extent_file is not None:
        entry = entries.get("ea.rofrs.data") or entries.get("ea.rofrs.too_large")
        found = band_areas(str(inputs.extent_file), areas["x"], areas["y"])
    elif "ea.rofrs.data" in entries:
        entry = entries["ea.rofrs.data"]
        found = band_areas(str(inputs.raw_folder / entry["file"]), areas["x"], areas["y"])
    elif "ea.rofrs.area_bands" in entries:
        entry = entries["ea.rofrs.area_bands"]
        path = inputs.raw_folder / entry["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise HazardsBuildError(f"{path.name}: does not match index.json")
        found = {**entry["found"], "severest": _read_area_bands(path, areas["code"])}
    else:
        raise HazardsBuildError(
            f"{inputs.raw_folder}: no ea.rofrs.data, no ea.rofrs.area_bands and no --extent-file; "
            "run fetch-hazards first (ADR-0029)")
    if entry is None:
        raise HazardsBuildError(f"{index_path}: no ea.rofrs entry; run fetch-hazards first")
    severest, multi_band = found["severest"], found["multiBand"]

    lad = json.loads(inputs.lad_indicators.read_text(encoding="utf-8"))
    by_code = {c["code"]: c for c in lad["councils"]}
    stray = {c for c in areas["council"] if c not in by_code}
    if stray:
        raise HazardsBuildError(f"small areas name councils absent from lad-indicators: {sorted(stray)[:5]}")

    english = [c["code"] for c in lad["councils"] if c["nation"] == "England"]
    rows: dict[str, dict] = {code: {"code": code, "areas": 0, "population": 0, "bands": {}} for code in english}
    # Every small area of the council, so that exposure can be read as a share of its residents.
    for council, residents in zip(areas["council"], areas["population"], strict=True):
        if council in rows:
            rows[council]["areas"] += 1
            rows[council]["population"] += int(residents)
    flagged = 0
    outside_england = 0
    for i, band in enumerate(severest):
        if band is None:
            continue
        council = areas["council"][i]
        if council not in rows:
            # A Scottish or Welsh centroid in an England extent is a border artefact of the
            # product's edge: counted and reported, never silently kept or redistributed.
            outside_england += 1
            continue
        slot = rows[council]["bands"].setdefault(band, {"areas": 0, "population": 0})
        slot["areas"] += 1
        slot["population"] += int(areas["population"][i])
        flagged += 1

    bands_present = found["bands"]
    doc = {
        "schemaVersion": 1,
        "snapshot": snapshot,
        "product": "Risk of Flooding from Rivers and Sea (RoFRS)",
        "bandField": found["bandField"],
        "bands": bands_present,
        "method": ("A small area counts in a band when its Census population-weighted centroid falls in an "
                   "extent of that band; an area in several bands counts once, under the most severe."),
        "totals": {"smallAreas": sum(r["areas"] for r in rows.values()),
                   "population": sum(r["population"] for r in rows.values()), "flagged": flagged, "multiBand": multi_band,
                   "outsideEngland": outside_england},
        "councils": [rows[code] for code in sorted(rows)],
        "notCovered": {
            "nations": ["Scotland", "Wales", "Northern Ireland"],
            "reason": "RoFRS covers England; NRW, SEPA and DfI Rivers extents wait on licence verification (B84).",
        },
    }
    schema = json.loads((schema_dir / "hazard-flood-exposure.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema, format_checker=jsonschema.FormatChecker())

    out_dir = out_root / "snapshots" / snapshot / FAMILY
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=True) + "\n"
    filename = "flood-exposure.json"
    (out_dir / filename).write_text(text, encoding="utf-8")

    sidecar = {
        "id": "hazard.flood_exposure",
        "title": "Small areas and residents in flood-risk areas per English council (EA RoFRS)",
        "role": "statistical",
        "path": f"snapshots/{snapshot}/{FAMILY}/{filename}",
        "format": "json",
        "schemaId": "hazard-flood-exposure",
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "bytes": len(text.encode("utf-8")),
        "sourceIds": sorted({entry.get("sourceId", "S43"), "S15", "S17", "S18"} - {None}),
        "referencePeriod": f"RoFRS edition retrieved {entry['retrievedAt'][:10]}; Census 2021/2022 small areas",
        "coverage": "England (RoFRS is an England product); Scotland, Wales and Northern Ireland listed as not covered",
        "provenance": "derived",
        "licence": OGL,
        "attribution": EA_ATTRIBUTION,
        "expectedCadence": "quarterly",
        "retrieval": {
            "method": ("Read offline from the EA extent file the online step cached (fetch-hazards, gate "
                       "G22) and the published small-area centroids (scenario family)."),
            "source": f"{entry.get('url', 'processed in the online step')} (sha256 {entry.get('sourceSha256', entry['sha256'])[:12]}…)",
            "retrievedAt": entry["retrievedAt"],
            "notes": ("Centroid-in-extent: the population-weighted centroid stands for the area, as the "
                      "Scenario Lab's straight-line distances do. Not a property-level or depth assessment."),
        },
    }
    manifest_schema = json.loads((schema_dir / "manifest.schema.json").read_text(encoding="utf-8"))
    dataset_schema = {"$schema": manifest_schema["$schema"], "definitions": manifest_schema["definitions"],
                      "$ref": "#/definitions/Dataset"}
    jsonschema.validate(sidecar, dataset_schema, format_checker=jsonschema.FormatChecker())
    prov = out_dir / "flood-exposure.provenance.json"
    prov.write_text(json.dumps(sidecar, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reports_dir.mkdir(parents=True, exist_ok=True)
    qa = {
        "snapshot": snapshot,
        "totals": doc["totals"],
        "nullGeometries": found["nullGeometries"],
        "bands": {b: {"councils": sum(1 for r in doc["councils"] if b in r["bands"]),
                      "areas": sum(r["bands"].get(b, {}).get("areas", 0) for r in doc["councils"]),
                      "population": sum(r["bands"].get(b, {}).get("population", 0) for r in doc["councils"])}
                  for b in bands_present},
        "spotChecks": "Gate G22: recount one coastal and one inland council independently from the raw extents",
    }
    report = reports_dir / f"hazards-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("hazards build %s: %d flagged of %d small areas", snapshot, flagged, doc["totals"]["smallAreas"])
    return [out_dir / filename, prov, report]


__all__ = ["BAND_ORDER", "HazardsBuildError", "HazardsInputs", "band_areas", "build_hazards",
           "derive_area_bands", "read_small_areas"]

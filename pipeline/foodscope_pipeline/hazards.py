"""Build the hazard family: flood exposure per council (Release 2, Stage 11; ADR-0029).

Two steps on the published UK small areas (the scenario family's closure inputs: every small
area's population-weighted centroid in EPSG:27700, S15–S18) and the Environment Agency's national
flood extents (S45):

- `derive_area_flags` (online, inside `fetch-hazards`): which of the extents each small area's
  centroid falls in, one column per extent layer, with an independent recount of two councils.
- `build_hazards` (offline): `<out_root>/snapshots/<snapshot>/hazard/flood-exposure.json`, per
  English council the small areas and Census residents exposed, with defences working and with no
  defences, at each likelihood. Scotland, Wales and Northern Ireland are listed as not covered —
  the extents are an England product — never zero-padded.

`higher` is the 1 in 100 (rivers) / 1 in 200 (sea) extent; `any` is that or the 1 in 1,000 extent.
The two states of the defences are never subtracted from each other: a defence can also send water
elsewhere, so the difference is not "people protected".

The Agency's own counts of homes and people at risk (S46) are published beside these estimates and are
the figure the app leads with (ADR-0029, fifth amendment): they count homes, and allow for defences
failing or being overtopped. `compare` measures how far the estimates are from them.

Centroid-in-extent is a stated approximation (the centroid stands for the area, as the Scenario
Lab's distances do); the method travels with every figure. The extents are not drawn on the map yet
(B82). Deterministic: same inputs, same output bytes.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import numpy as np
import shapely

from foodscope_pipeline.sources.ea_flood_counts import BANDS, read_flood_counts

logger = logging.getLogger(__name__)

FAMILY = "hazard"
SOURCE = "ea.rs_extents"
COUNTS = "ea.rofrs_key_summary"
COUNTS_PRODUCT = "Risk of Flooding from Rivers and Sea - Key Summary Information"
PRODUCT = "Rivers and Sea defended and undefended flood risk extents - present day"
OGL = "Open Government Licence v3.0"
EA_ATTRIBUTION = "© Environment Agency copyright and/or database right 2026. All rights reserved."
DEFENCES = ("defended", "undefended")
LIKELIHOODS = ("higher", "lower")
FLAGS = tuple(f"{d}_{k}" for d in DEFENCES for k in LIKELIHOODS)
# Recounted by a second method while the file is in hand (gate G22): Great Yarmouth, coastal and the
# Release 2 pilot, and York, inland.
RECOUNT_COUNCILS = ("E07000145", "E06000014")
BATCH_FEATURES = 20_000


class HazardsBuildError(RuntimeError):
    """The hazard inputs are missing or do not reconcile."""


@dataclass(frozen=True)
class HazardsInputs:
    raw_folder: Path          # pipeline/raw/ea/<extents snapshot>/ (S45)
    counts_folder: Path       # pipeline/raw/ea/<counts snapshot>/ (S46)
    scenario_dir: Path        # public/data/snapshots/<scenario>/scenario/
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json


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


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def match_layers(vector_path: str, wanted: list[dict]) -> dict[str, str]:
    """Flag → the layer's name in the file. Case and punctuation may differ; anything else stops."""
    import pyogrio

    if tuple(sorted(w["id"] for w in wanted)) != tuple(sorted(FLAGS)):
        raise HazardsBuildError(f"config: layer ids must be {FLAGS}, found {[w['id'] for w in wanted]}")
    present = [str(name) for name, _ in pyogrio.list_layers(vector_path)]
    out: dict[str, str] = {}
    for w in wanted:
        hits = [n for n in present if _squash(n) == _squash(w["layer"])]
        if len(hits) != 1:
            raise HazardsBuildError(f"layer {w['layer']} not found once in the file; layers there: {present}")
        crs = str(pyogrio.read_info(vector_path, layer=hits[0])["crs"])
        if "27700" not in crs:
            raise HazardsBuildError(f"{hits[0]}: CRS is {crs}, expected EPSG:27700")
        out[w["id"]] = hits[0]
    return out


def centroids_in_layer(vector_path: str, layer: str, x: np.ndarray, y: np.ndarray,
                       batch: int = BATCH_FEATURES) -> tuple[np.ndarray, dict]:
    """Whether each centroid falls in the layer, read `batch` polygons at a time (the national file
    is larger than memory allows for), with the feature and null-geometry counts."""
    import pyogrio

    features = int(pyogrio.read_info(vector_path, layer=layer, force_feature_count=True)["features"])
    if features == 0:
        raise HazardsBuildError(f"{layer}: no features")
    tree = shapely.STRtree(shapely.points(np.column_stack([x, y])))
    inside = np.zeros(len(x), dtype=bool)
    done = nulls = 0
    while done < features:
        _, _, wkb, _ = pyogrio.raw.read(vector_path, layer=layer, columns=[], skip_features=done, max_features=batch)
        if len(wkb) == 0:
            raise HazardsBuildError(f"{layer}: read stalled at {done} of {features} features")
        geoms = shapely.from_wkb(wkb)
        nulls += int(shapely.is_missing(geoms).sum())
        inside[tree.query(geoms, predicate="intersects")[1]] = True
        done += len(wkb)
        logger.info("%s: %d of %d polygons", layer, done, features)
    return inside, {"features": features, "nullGeometries": nulls}


def recount_council(vector_path: str, layer: str, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The same question asked another way: GDAL's own spatial filter, one centroid at a time."""
    import pyogrio

    return np.array([len(pyogrio.raw.read(vector_path, layer=layer, columns=[], mask=shapely.Point(px, py))[2]) > 0
                     for px, py in zip(x, y, strict=True)], dtype=bool)


def derive_area_flags(vector_path: str, scenario_dir: Path, wanted: list[dict],
                      batch: int = BATCH_FEATURES) -> tuple[bytes, dict]:
    """What is kept of the national file: `code` and one 0/1 column per extent, flagged areas only."""
    areas = read_small_areas(scenario_dir)
    names = match_layers(vector_path, wanted)
    columns: dict[str, np.ndarray] = {}
    layers: dict[str, dict] = {}
    recount: dict[str, dict] = {}
    council = np.array(areas["council"])
    for flag in FLAGS:
        columns[flag], counts = centroids_in_layer(vector_path, names[flag], areas["x"], areas["y"], batch)
        layers[flag] = {"layer": names[flag], **counts}
        for code in RECOUNT_COUNCILS:
            at = np.flatnonzero(council == code)
            if len(at) == 0:
                continue
            again = recount_council(vector_path, names[flag], areas["x"][at], areas["y"][at])
            if not np.array_equal(again, columns[flag][at]):
                raise HazardsBuildError(f"{names[flag]}: recount of {code} disagrees "
                                        f"({int(again.sum())} against {int(columns[flag][at].sum())} areas)")
            recount.setdefault(code, {"areas": len(at)})[flag] = int(again.sum())
    flagged = np.flatnonzero(np.any([columns[f] for f in FLAGS], axis=0))
    rows = sorted((areas["code"][i], *(int(columns[f][i]) for f in FLAGS)) for i in flagged)
    body = ",".join(("code", *FLAGS)) + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)
    return body.encode("utf-8"), {"layers": layers, "recount": recount}


def _read_area_flags(path: Path, codes: list[str]) -> dict[str, np.ndarray]:
    index = {c: i for i, c in enumerate(codes)}
    out = {f: np.zeros(len(codes), dtype=bool) for f in FLAGS}
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        if next(reader, None) != ["code", *FLAGS]:
            raise HazardsBuildError(f"{path.name}: unexpected header")
        seen: set[str] = set()
        for code, *values in reader:
            if code not in index or code in seen or len(values) != len(FLAGS) or set(values) - {"0", "1"}:
                raise HazardsBuildError(f"{path.name}: row not recognised: {code} {values}")
            seen.add(code)
            for flag, v in zip(FLAGS, values, strict=True):
                out[flag][index[code]] = v == "1"
    return out


def _entries(folder: Path) -> dict[str, dict]:
    index_path = folder / "index.json"
    if not index_path.is_file():
        raise HazardsBuildError(f"{index_path}: missing; run the fetch (GitHub Actions) first")
    return {e["id"]: e for e in json.loads(index_path.read_text(encoding="utf-8"))["files"]}


def _checked(folder: Path, entry: dict) -> Path:
    path = folder / entry["file"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
        raise HazardsBuildError(f"{path.name}: does not match index.json")
    return path


def compare(councils: list[dict], names: dict[str, str]) -> dict:
    """How far the centroid estimates are from the Agency's own counts, as shares of residents.

    Shares, not people: the Agency's people are homes times an average household, about a tenth more
    than the Census counts, so the two sets of people are not on one base.
    """
    rows = []
    for c in councils:
        o = c["official"]["sharePercent"]
        total = c["population"]
        rows.append({
            "code": c["code"], "name": names[c["code"]],
            "official": round(o["high"] + o["medium"] + o["low"], 3),
            "officialWithVeryLow": round(sum(o[b] for b in BANDS), 3),
            "officialPeople": round(sum(c["official"]["people"][b] for b in BANDS[:3])),
            "defended": round(100 * c["defended"]["any"]["population"] / total, 3) if total else None,
            "undefended": round(100 * c["undefended"]["any"]["population"] / total, 3) if total else None,
        })
    usable = [r for r in rows if r["defended"] is not None]
    gap = np.array([r["defended"] - r["official"] for r in usable])

    def correlation(a: str, b: str) -> float | None:
        x, y = (np.array([r[k] for r in usable]) for k in (a, b))
        return round(float(np.corrcoef(x, y)[0, 1]), 3) if len(usable) > 2 and x.std() and y.std() else None

    zero = [r for r in usable if r["defended"] == 0]
    return {
        "unit": "per cent of people",
        "defendedAgainstOfficial": {
            "councils": len(usable),
            "within1Point": int((abs(gap) <= 1).sum()),
            "within2Points": int((abs(gap) <= 2).sum()),
            "over5Points": int((abs(gap) > 5).sum()),
            "estimateLower": int((gap < 0).sum()),
            "medianGap": round(float(np.median(gap)), 3),
            "correlation": correlation("defended", "official"),
        },
        "undefendedAgainstOfficialWithVeryLow": {"correlation": correlation("undefended", "officialWithVeryLow")},
        "noneExposedWithDefences": {
            "councils": len(zero),
            "officialPeople": sum(r["officialPeople"] for r in zero),
            "officialOver100People": sum(r["officialPeople"] > 100 for r in zero),
        },
        "councils": sorted(rows, key=lambda r: (-abs((r["defended"] or 0) - r["official"]), r["code"])),
    }


def build_hazards(snapshot: str, inputs: HazardsInputs, out_root: Path, reports_dir: Path,
                  schema_dir: Path) -> list[Path]:
    """Write the hazard family for `snapshot`; returns the files written."""
    entry = _entries(inputs.raw_folder).get(f"{SOURCE}.areas")
    if entry is None:
        raise HazardsBuildError(f"{inputs.raw_folder}: no {SOURCE}.areas; run fetch-hazards first (ADR-0029)")
    path = _checked(inputs.raw_folder, entry)
    counts_entry = _entries(inputs.counts_folder).get(COUNTS)
    if counts_entry is None:
        raise HazardsBuildError(f"{inputs.counts_folder}: no {COUNTS}; run fetch-reference --set flood-counts first")
    areas = read_small_areas(inputs.scenario_dir)
    flags = _read_area_flags(path, areas["code"])
    layers = entry["found"]["layers"]

    lad = json.loads(inputs.lad_indicators.read_text(encoding="utf-8"))
    known = {c["code"] for c in lad["councils"]}
    stray = set(areas["council"]) - known
    if stray:
        raise HazardsBuildError(f"small areas name councils absent from lad-indicators: {sorted(stray)[:5]}")
    english = sorted(c["code"] for c in lad["councils"] if c["nation"] == "England")

    names = {c["code"]: c["name"] for c in lad["councils"] if c["nation"] == "England"}
    official = read_flood_counts(_checked(inputs.counts_folder, counts_entry), {n: c for c, n in names.items()})

    council = np.array(areas["council"])
    population = areas["population"]
    in_england = np.isin(council, english)
    exposed = {d: {"higher": flags[f"{d}_higher"], "any": flags[f"{d}_higher"] | flags[f"{d}_lower"]}
               for d in DEFENCES}

    def count(where: np.ndarray) -> dict:
        return {"areas": int(where.sum()), "population": int(population[where].sum())}

    def summary(where: np.ndarray) -> dict:
        return {**count(where), **{d: {k: count(where & m) for k, m in exposed[d].items()} for d in DEFENCES}}

    anywhere = exposed["defended"]["any"] | exposed["undefended"]["any"]
    england = summary(in_england)
    doc = {
        "schemaVersion": 3,
        "snapshot": snapshot,
        "product": PRODUCT,
        "extentsRetrieved": entry["retrievedAt"][:10],
        "official": {
            "product": COUNTS_PRODUCT,
            "edition": official["edition"],
            "householdSize": official["householdSize"],
        },
        "layers": [{"defences": d, "likelihood": k, "layer": layers[f"{d}_{k}"]["layer"],
                    "features": layers[f"{d}_{k}"]["features"]} for d in DEFENCES for k in LIKELIHOODS],
        "method": ("A small area is exposed when its Census population-weighted centroid falls in the extent. "
                   "'higher' is the 1 in 100 a year (rivers) or 1 in 200 (sea) extent; 'any' is that or the "
                   "1 in 1,000 extent. An area in both counts once."),
        "totals": {
            **england,
            "official": official["england"],
            # Centroids in the likelier extent but not in the rarer one, which should contain it.
            "notNested": {d: int((in_england & flags[f"{d}_higher"] & ~flags[f"{d}_lower"]).sum()) for d in DEFENCES},
            # A Scottish or Welsh centroid in an England extent is an artefact of the product's edge:
            # counted and reported, never silently kept or redistributed.
            "outsideEngland": int((anywhere & ~in_england).sum()),
        },
        "councils": [{"code": code, **summary(council == code), "official": official["councils"][code]}
                     for code in english],
        "notCovered": {
            "nations": ["Scotland", "Wales", "Northern Ireland"],
            "reason": "The extents cover England; NRW, SEPA and DfI Rivers extents wait on licence verification (B84).",
        },
    }
    for d in DEFENCES:
        for k in ("higher", "any"):
            for unit in ("areas", "population"):
                if sum(r[d][k][unit] for r in doc["councils"]) != england[d][k][unit]:
                    raise HazardsBuildError(f"council {unit} do not add up to England's ({d}, {k})")
    schema = json.loads((schema_dir / "hazard-flood-exposure.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema, format_checker=jsonschema.FormatChecker())

    out_dir = out_root / "snapshots" / snapshot / FAMILY
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=True) + "\n"
    filename = "flood-exposure.json"
    (out_dir / filename).write_text(text, encoding="utf-8")

    sidecar = {
        "id": "hazard.flood_exposure",
        "title": "People at risk of flooding from rivers and the sea, per English council: the Environment Agency's counts, and residents in its flood extents",
        "role": "statistical",
        "path": f"snapshots/{snapshot}/{FAMILY}/{filename}",
        "format": "json",
        "schemaId": "hazard-flood-exposure",
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "bytes": len(text.encode("utf-8")),
        "sourceIds": sorted({entry["sourceId"], counts_entry["sourceId"], "S15", "S18"}),
        "referencePeriod": (f"Counts at risk, {official['edition']} edition; present-day extents retrieved "
                            f"{entry['retrievedAt'][:10]}; Census 2021 small areas"),
        "coverage": "England; Scotland, Wales and Northern Ireland listed as not covered",
        "provenance": "derived",
        "licence": OGL,
        "attribution": EA_ATTRIBUTION,
        "expectedCadence": "quarterly",
        "retrieval": {
            "method": ("The online step (fetch-hazards) tested every small-area centroid (scenario family) against "
                       "the national extents and kept the result; the figures are built from it offline. The "
                       "Agency's counts are read from its two workbooks as published."),
            "source": (f"{entry['url']} (sha256 {entry['sourceSha256'][:12]}…); "
                       f"{counts_entry['url']} (sha256 {counts_entry['sha256'][:12]}…)"),
            "retrievedAt": max(entry["retrievedAt"], counts_entry["retrievedAt"]),
            "notes": ("The Agency's counts are homes at risk times an average household, and allow for defences "
                      "failing or being overtopped. The exposure estimates do not. Centroid-in-extent: the population-weighted centroid stands for the area, as the "
                      "Scenario Lab's straight-line distances do. Defended extents assume defences work as "
                      "designed; undefended ones ignore them. Not a property-level or depth assessment."),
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
        "layers": layers,
        "recount": entry["found"]["recount"],
        "againstOfficialCounts": compare(doc["councils"], names),
        "councilsWithNoExposure": {d: sum(1 for r in doc["councils"] if r[d]["any"]["areas"] == 0) for d in DEFENCES},
    }
    report = reports_dir / f"hazards-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("hazards build %s: %d of %d small areas exposed with defences working, %d with none", snapshot,
                england["defended"]["any"]["areas"], england["areas"], england["undefended"]["any"]["areas"])
    return [out_dir / filename, prov, report]


__all__ = ["FLAGS", "HazardsBuildError", "HazardsInputs", "build_hazards", "centroids_in_layer",
           "derive_area_flags", "match_layers", "read_small_areas", "recount_council"]

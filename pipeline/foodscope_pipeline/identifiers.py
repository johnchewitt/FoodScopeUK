"""Build the identifiers family: UPRN and USRN counts per council (Stage 10, Release 2).

Offline: reads the derived counts the online step committed (`fetch-identifiers`,
`pipeline/raw/os-identifiers/<snapshot>/`) and the published council list (the local family's
`lad-indicators.json`), and writes `<out_root>/snapshots/<snapshot>/identifiers/` with a
`*.provenance.json` sidecar that `publish` lists in the manifest:

- `council-identifier-counts.json`: one row per Great Britain council — addressable locations
  (OS Open UPRN, S39) and streets (OS Open USRN, S40) — with the assignment accounting
  (row totals, unassigned points) carried through from the fetch. Northern Ireland's eleven
  councils are listed under `notCovered`: the identifiers are a Great Britain product and
  Pointer, NI's equivalent, is not an open product (stated, never padded with zeros).

Every lost row is accounted for; totals must reconcile with the fetch's schema records.
Deterministic: same inputs, same output bytes.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import jsonschema

logger = logging.getLogger(__name__)

FAMILY = "identifiers"
OGL = "Open Government Licence v3.0"
ATTRIBUTION = ("Contains OS data © Crown copyright and database right 2026. Contains Royal Mail data "
               "© Royal Mail copyright and database right 2026. Contains GeoPlace data © Local "
               "Government Information House Limited copyright and database right 2026.")
NATIONS_COVERED = ("England", "Scotland", "Wales")


class IdentifiersBuildError(RuntimeError):
    """The identifiers inputs are missing or do not reconcile."""


@dataclass(frozen=True)
class IdentifiersInputs:
    raw_folder: Path          # pipeline/raw/os-identifiers/<snapshot>/
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json


def _read_counts(path: Path) -> dict[str, int]:
    if not path.is_file():
        raise IdentifiersBuildError(f"{path}: missing; run fetch-identifiers (GitHub Actions) first")
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        if header != ["council", "count"]:
            raise IdentifiersBuildError(f"{path.name}: unexpected header {header}")
        rows = {code: int(count) for code, count in reader}
    if len(rows) == 0:
        raise IdentifiersBuildError(f"{path.name}: no rows")
    return rows


def _index_entry(index: dict, item_id: str, folder: Path) -> dict:
    for e in index["files"]:
        if e["id"] == item_id:
            return e
    raise IdentifiersBuildError(f"{folder / 'index.json'}: no entry {item_id}; run fetch-identifiers first")


def _compact(obj: object) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True)


def build_identifiers(snapshot: str, inputs: IdentifiersInputs, out_root: Path, reports_dir: Path,
                      schema_dir: Path) -> list[Path]:
    """Write the identifiers family for `snapshot`; returns the files written."""
    folder = inputs.raw_folder
    index_path = folder / "index.json"
    if not index_path.is_file():
        raise IdentifiersBuildError(f"{index_path}: missing; run fetch-identifiers (GitHub Actions) first")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    uprn_entry = _index_entry(index, "os.uprn_council_counts", folder)
    usrn_entry = _index_entry(index, "os.usrn_council_counts", folder)
    uprn_schema = json.loads((folder / "uprn-schema.json").read_text(encoding="utf-8"))
    uprn = _read_counts(folder / "uprn-council-counts.csv")
    usrn = _read_counts(folder / "usrn-council-counts.csv")

    lad = json.loads(inputs.lad_indicators.read_text(encoding="utf-8"))
    councils = lad["councils"]
    codes = {c["code"] for c in councils}
    stray = (set(uprn) | set(usrn)) - codes
    if stray:
        raise IdentifiersBuildError(f"counts name councils absent from lad-indicators: {sorted(stray)}")

    covered = [c for c in councils if c["nation"] in NATIONS_COVERED]
    missing = [c["code"] for c in covered if c["code"] not in uprn or c["code"] not in usrn]
    if missing:
        raise IdentifiersBuildError(f"GB councils without counts: {sorted(missing)}")
    not_covered = sorted(c["code"] for c in councils if c["nation"] not in NATIONS_COVERED)

    rows = [{"code": c["code"], "uprns": uprn[c["code"]], "usrns": usrn[c["code"]]}
            for c in sorted(covered, key=lambda c: c["code"])]
    assigned = sum(r["uprns"] for r in rows)
    if assigned + uprn_schema["unassigned"] != uprn_schema["rows"]:
        raise IdentifiersBuildError(
            f"UPRN accounting does not reconcile: {assigned} assigned + {uprn_schema['unassigned']} "
            f"unassigned != {uprn_schema['rows']} rows")

    doc = {
        "schemaVersion": 1,
        "snapshot": snapshot,
        "totals": {
            "uprns": uprn_schema["rows"],
            "uprnsAssigned": assigned,
            "uprnsUnassigned": uprn_schema["unassigned"],
            "usrnsAssigned": sum(r["usrns"] for r in rows),
        },
        "councils": rows,
        "notCovered": {
            "codes": not_covered,
            "reason": ("OS Open UPRN and USRN cover Great Britain; Northern Ireland's Pointer "
                       "is not an open product."),
        },
    }
    schema = json.loads((schema_dir / "identifiers-council-counts.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(doc, schema, format_checker=jsonschema.FormatChecker())

    out_dir = out_root / "snapshots" / snapshot / FAMILY
    out_dir.mkdir(parents=True, exist_ok=True)
    text = _compact(doc) + "\n"
    filename = "council-identifier-counts.json"
    (out_dir / filename).write_text(text, encoding="utf-8")

    sidecar = {
        "id": "identifiers.council_counts",
        "title": "Addressable locations (UPRN) and streets (USRN) per council (OS Open Identifiers, GB)",
        "role": "statistical",
        "path": f"snapshots/{snapshot}/{FAMILY}/{filename}",
        "format": "json",
        "schemaId": "identifiers-council-counts",
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "bytes": len(text.encode("utf-8")),
        "sourceIds": ["S39", "S40"],
        "referencePeriod": f"OS Open UPRN and OS Open USRN editions retrieved {uprn_entry['retrievedAt'][:10]}",
        "coverage": ("Great Britain: the 350 English, Scottish and Welsh councils. Northern Ireland's "
                     "11 councils are listed as not covered (Pointer is not an open product)."),
        "provenance": "derived",
        "licence": OGL,
        "attribution": ATTRIBUTION,
        "expectedCadence": "quarterly",
        "retrieval": {
            "method": ("Read offline from the derived counts the online step committed "
                       "(fetch-identifiers, GitHub Actions): point-in-polygon on the full-resolution "
                       "BFE council boundaries in EPSG:27700, the edition that assigns stores (ADR-0020)."),
            "source": (f"{uprn_entry['sourceUrl']} (source md5 {uprn_entry['sourceMd5']}, counts sha256 "
                       f"{uprn_entry['sha256'][:12]}…); {usrn_entry['sourceUrl']} (source md5 "
                       f"{usrn_entry['sourceMd5']}, counts sha256 {usrn_entry['sha256'][:12]}…)"),
            "retrievedAt": max(uprn_entry["retrievedAt"], usrn_entry["retrievedAt"]),
            "notes": ("A UPRN is counted in the council whose polygon contains its point; a USRN where a "
                      "point on its line falls. Points in no council (at sea, outside the boundary "
                      "edition) are counted as unassigned, never redistributed. Counts are of "
                      "identifiers, not dwellings or households."),
        },
    }
    manifest_schema = json.loads((schema_dir / "manifest.schema.json").read_text(encoding="utf-8"))
    dataset_schema = {"$schema": manifest_schema["$schema"], "definitions": manifest_schema["definitions"],
                      "$ref": "#/definitions/Dataset"}
    jsonschema.validate(sidecar, dataset_schema, format_checker=jsonschema.FormatChecker())
    prov = out_dir / "council-identifier-counts.provenance.json"
    prov.write_text(json.dumps(sidecar, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    reports_dir.mkdir(parents=True, exist_ok=True)
    nations = {}
    by_code = {c["code"]: c for c in councils}
    for r in rows:
        n = by_code[r["code"]]["nation"]
        nations.setdefault(n, {"uprns": 0, "usrns": 0, "councils": 0})
        nations[n]["uprns"] += r["uprns"]
        nations[n]["usrns"] += r["usrns"]
        nations[n]["councils"] += 1
    qa = {
        "snapshot": snapshot,
        "totals": doc["totals"],
        "byNation": dict(sorted(nations.items())),
        "unassignedShare": round(uprn_schema["unassigned"] / uprn_schema["rows"], 6),
        "notCovered": not_covered,
        "spotChecks": "Gate G20: recount three councils (one per GB nation) independently from the raw file",
    }
    report = reports_dir / f"identifiers-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("identifiers build %s: %d GB councils, %d UPRNs assigned", snapshot, len(rows), assigned)
    return [out_dir / filename, prov, report]


__all__ = ["IdentifiersBuildError", "IdentifiersInputs", "build_identifiers"]

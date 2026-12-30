"""Build the establishments family: registered care homes per council or county (Stage 11).

Offline: reads the care-home rows of a CQC register file provided by hand
(`pipeline/raw/cqc-provided/<edition>/`, written by `extract-cqc`) and writes
`<out_root>/snapshots/<snapshot>/establishments/`:

- `care-homes.json`: for England, the care homes in each **register authority**. CQC publishes two
  files, and they support different geographies, so the document says which one it was built from
  (`basis`):

  - `coordinates` — the care directory with filters (`cqc.care_directory`): each home is located by
    CQC's latitude and longitude, point-in-polygon on the full-resolution BFE council boundaries
    (EPSG:27700, ADR-0020). Every row is one council. The register's own authority name is an
    independent check: more than 0.1 % outside it stops the build.
  - `register_authority` — the CQC directory (`cqc.directory_care_homes`), the fallback when the
    monthly file is late. It has no coordinates and names the authority responsible for social care,
    which in two-tier areas is the **county**: a shire district has no figure of its own. Names are
    matched exactly to ONS's list (S18, MYE2), which also gives each county's districts.

  Homes with no authority or coordinates are counted and reported, never placed by guesswork. Beds
  are `null` when the file does not record them; a blank or zero bed number is "unknown", not zero.

- **One home, two registrations.** CQC lists homes that two providers are jointly responsible for
  (dual registrations); each counts once, with the beds of CQC's primary record. Registrations with
  the same name and postcode but different providers that are not on the list also count once: the
  register can hold a former owner's registration until it is cancelled. Both totals are published.
- **Dormant** homes are registered but not in use. They are in the count, as in CQC's own filter,
  and their number is published beside it.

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
from dataclasses import dataclass, field, replace
from pathlib import Path

import jsonschema
import numpy as np
import shapely
from pyproj import Transformer

from foodscope_pipeline.sources import cqc_directory as cqc
from foodscope_pipeline.sources.cqc_directory import NURSING, is_care_home, service_types
from foodscope_pipeline.sources.ons_mye import read_counties

logger = logging.getLogger(__name__)

FAMILY = "establishments"
OGL = "Open Government Licence v3.0"
CQC_ATTRIBUTION = "Contains information from the Care Quality Commission, licensed under the Open Government Licence v3.0."
ONS_ATTRIBUTION = "Source: Office for National Statistics licensed under the Open Government Licence v3.0."
DIRECTORY_ID = "cqc.directory_care_homes"
FILTERS_ID = "cqc.care_directory"
DUAL_ID = "cqc.dual_registrations"
# Placement check: homes whose coordinates fall outside the authority CQC names. The December 2026
# edition has none; more than 0.1 % means the coordinates or the boundaries are wrong.
MAX_ASTRAY_SHARE = 0.001
# Not an authority: the register's own markers for a location without one.
NO_AUTHORITY = ("", "Unspecified")


class EstablishmentsBuildError(RuntimeError):
    """The care directory inputs are missing or do not have the expected shape."""


@dataclass(frozen=True)
class EstablishmentsInputs:
    provided_dir: Path        # pipeline/raw/cqc-provided/<edition>/
    bfe_dir: Path             # pipeline/raw/ons-lad-boundaries/<edition>/ (coordinates basis)
    lad_indicators: Path      # public/data/snapshots/<local>/local/lad-indicators.json
    mye_workbook: Path | None = None  # pipeline/raw/ons/<snapshot>/mye25tablesuk.xlsx (counties)


@dataclass
class Home:
    """One registration, or one home once its registrations are merged."""

    id: str
    name: str
    postcode: str
    provider: str
    nursing: bool | None
    beds: int | None = None
    authority: str | None = None
    lat: float | None = None
    lon: float | None = None
    dormant: bool | None = None
    primary: bool = False
    registrations: int = field(default=1)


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
        homes.append(Home(id=r["CQC Location ID (for office use only)"], name=r["Name"], postcode=r["Postcode"],
                          provider=r["CQC Provider ID (for office use only)"],
                          nursing=NURSING in types, authority=None if authority in NO_AUTHORITY else authority))
    return {"homes": homes, "schema": {"file": path.name, "rows": len(rows), "rejects": {},
                                       "fieldsUsed": {"name": "Name", "postcode": "Postcode",
                                                      "careHome": "Service types", "nursing": "Service types",
                                                      "provider": "CQC Provider ID (for office use only)", "authority": "Local authority",
                                                      "beds": None, "lat": None, "lon": None}}}


def read_care_homes(path: Path) -> dict:
    """The care-home rows of the care directory with filters (sources/cqc_directory.extract_filters)."""
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if missing := [c for c in cqc.FILTERS_KEPT if c not in (reader.fieldnames or [])]:
            raise EstablishmentsBuildError(f"{path.name}: lacks columns {missing}")
        rows = list(reader)
    homes: list[Home] = []
    rejects: dict[str, int] = {}
    for r in rows:
        if r[cqc.F_CARE_HOME] != "Y":
            raise EstablishmentsBuildError(f"{path.name}: {r[cqc.F_NAME]} is not a care home")
        beds = int(float(r[cqc.F_BEDS] or 0))
        home = Home(id=r[cqc.F_ID], name=r[cqc.F_NAME], postcode=r[cqc.F_POSTCODE], provider=r[cqc.F_PROVIDER],
                    nursing=r[cqc.F_NURSING] == "Y", beds=beds if beds > 0 else None,
                    authority=r[cqc.F_AUTHORITY] or None, dormant=r[cqc.F_DORMANT] == "Y",
                    primary=r[cqc.F_PRIMARY] == "Y")
        if not r[cqc.F_LAT] or not r[cqc.F_LON]:
            rejects["no_coordinates"] = rejects.get("no_coordinates", 0) + 1
        else:
            try:
                home.lat, home.lon = float(r[cqc.F_LAT]), float(r[cqc.F_LON])
            except ValueError:
                rejects["bad_coordinates"] = rejects.get("bad_coordinates", 0) + 1
        homes.append(home)
    return {"homes": homes, "schema": {
        "file": path.name, "rows": len(rows), "rejects": rejects,
        "fieldsUsed": {"name": cqc.F_NAME, "postcode": cqc.F_POSTCODE, "careHome": cqc.F_CARE_HOME,
                       "nursing": cqc.F_NURSING, "provider": cqc.F_PROVIDER, "authority": cqc.F_AUTHORITY,
                       "beds": cqc.F_BEDS, "dormant": cqc.F_DORMANT, "lat": cqc.F_LAT, "lon": cqc.F_LON}}}


def read_dual_registrations(path: Path) -> list[tuple[str, str]]:
    """CQC's dual registrations as pairs of location IDs."""
    with path.open(encoding="utf-8", newline="") as f:
        return [(r[cqc.F_ID], r[cqc.D_LINKED]) for r in csv.DictReader(f) if r["Relationship"] == "Dual Registration"]


def merge_registrations(homes: list[Home], listed: list[tuple[str, str]] = ()) -> tuple[list[Home], int, int]:
    """One entry per home; the registrations merged from CQC's list, and those merged by name.

    By name: same name and postcode with different providers. The same provider listing the same name
    twice at a postcode is two homes (e.g. 200 and 202 of one street). Registrations that name
    different authorities are never merged.
    """
    parent = list(range(len(homes)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(group: list[int]) -> None:
        if len({homes[i].authority for i in group if homes[i].authority}) > 1:
            return
        roots = sorted({find(i) for i in group})
        for r in roots[1:]:
            parent[r] = roots[0]

    index = {h.id: i for i, h in enumerate(homes)}
    for a, b in listed:
        if a in index and b in index:
            join([index[a], index[b]])
    after_list = sum(1 for i in range(len(homes)) if find(i) == i)

    named: dict[tuple[str, str], list[int]] = defaultdict(list)
    for i, h in enumerate(homes):
        key = (re.sub(r"[^a-z0-9]+", " ", h.name.lower()).strip(), re.sub(r"\s+", "", h.postcode.upper()))
        if all(key) and h.provider:
            named[key].append(i)
    for group in named.values():
        if len(group) > 1 and len({homes[i].provider for i in group}) == len(group):
            join(group)

    clusters: dict[int, list[Home]] = defaultdict(list)
    for i, h in enumerate(homes):
        clusters[find(i)].append(h)
    out = []
    for group in clusters.values():
        # CQC's primary record leads; the others fill what it lacks.
        group = sorted(group, key=lambda h: (not h.primary, h.id))
        lead = group[0]
        located = next((h for h in group if h.lat is not None), lead)
        nursing = [h.nursing for h in group if h.nursing is not None]
        dormant = [h.dormant for h in group if h.dormant is not None]
        out.append(replace(lead, nursing=any(nursing) if nursing else None,
                           beds=next((h.beds for h in group if h.beds is not None), None),
                           authority=next((h.authority for h in group if h.authority), None),
                           lat=located.lat, lon=located.lon,
                           dormant=all(dormant) if dormant else None, registrations=len(group)))
    return out, len(homes) - after_list, after_list - len(out)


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
        dual_path, _ = load_provided(inputs.provided_dir, DUAL_ID)
        homes, dual, repeated = merge_registrations(data["homes"], read_dual_registrations(dual_path))
        bfe_path, _ = load_provided(inputs.bfe_dir, "ons.lad25_bfe")
        councils = read_bfe(bfe_path)
        placed = assign_councils(homes, councils.codes, councils.geoms)
        authorities = [{"code": code, "name": c["name"], "tier": "council", "population": c.get("population"),
                        "councils": [code]} for code, c in sorted(english.items())]
        # CQC's own authority (council or county) is an independent check on every placement.
        if inputs.mye_workbook is None:
            raise EstablishmentsBuildError("checking the placement needs ONS MYE2 (counties and their districts)")
        name_of = {c: a["name"] for a in _authorities(english, inputs.mye_workbook) for c in a["councils"]}
        astray = [f"{h.name}, {h.postcode}: register {h.authority}, map {name_of.get(p)}"
                  for h, p in zip(homes, placed, strict=True)
                  if p in name_of and h.authority and name_of[p] != h.authority]
        if len(astray) > MAX_ASTRAY_SHARE * len(homes):
            raise EstablishmentsBuildError(f"{len(astray)} homes fall outside the authority CQC names: {astray[:5]}")
        known = {a["code"] for a in authorities}
        # A CQC location landing in Wales or Scotland is a border or coordinate artefact.
        outside_england = sum(1 for p in placed if p is not None and p not in known)
        register = "CQC care directory with filters"
    else:
        if inputs.mye_workbook is None:
            raise EstablishmentsBuildError("the CQC directory needs ONS MYE2 (counties and their districts)")
        astray = []
        data = read_directory_homes(csv_path)
        homes, dual, repeated = merge_registrations(data["homes"])
        authorities = _authorities(english, inputs.mye_workbook)
        by_name = {a["name"]: a["code"] for a in authorities}
        unknown = sorted({h.authority for h in homes if h.authority and h.authority not in by_name})
        if unknown:
            raise EstablishmentsBuildError(f"register authorities absent from ONS's list: {unknown}")
        placed = [by_name[h.authority] if h.authority else None for h in homes]
        register = "CQC directory"

    has_beds = data["schema"]["fieldsUsed"]["beds"] is not None
    has_nursing = any(h.nursing is not None for h in homes)
    has_dormant = any(h.dormant is not None for h in homes)
    rows = {a["code"]: {**a, "careHomes": 0, "registrations": 0, "nursing": 0 if has_nursing else None,
                        "beds": 0 if has_beds else None,
                        "dormant": 0 if has_dormant else None} for a in authorities}
    beds_unknown = 0
    for home, code in zip(homes, placed, strict=True):
        if code is None or code not in rows:
            continue
        row = rows[code]
        row["careHomes"] += 1
        row["registrations"] += home.registrations
        if has_nursing and home.nursing:
            row["nursing"] += 1
        if has_dormant and home.dormant:
            row["dormant"] += 1
        if has_beds:
            if home.beds is None:
                beds_unknown += 1
            else:
                row["beds"] += home.beds

    assigned = sum(r["careHomes"] for r in rows.values())
    unassigned = sum(1 for p in placed if p is None)
    if assigned + unassigned + outside_england != len(homes) or len(homes) + dual + repeated != len(data["homes"]):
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
            "repeatedRegistrations": repeated,
            "careHomes": len(homes),
            "assigned": assigned,
            "unassigned": unassigned,
            "outsideEngland": outside_england,
            "nursing": sum(1 for h in homes if h.nursing) if has_nursing else None,
            "beds": sum(r["beds"] for r in rows.values()) if has_beds else None,
            "dormant": sum(1 for h in homes if h.dormant) if has_dormant else None,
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
             "(EPSG:27700, ADR-0020), checked against the authority the register names")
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
            "notes": ("Register facts, not occupancy. A home registered by two providers counts once; dormant homes are included. "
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
          "outsideNamedAuthority": astray, "unassignedHomes": sorted(f"{h.name}, {h.postcode}" for h, p in zip(homes, placed, strict=True) if p is None),
          "authoritiesWithoutHomes": [r["name"] for r in doc["authorities"] if r["careHomes"] == 0],
          "spotChecks": "Filter the provided CSV by local authority and service type and count by hand"}
    report = reports_dir / f"establishments-qa-{snapshot}.json"
    report.write_text(json.dumps(qa, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("establishments build %s (%s): %d homes, %d assigned", snapshot, basis, len(homes), assigned)
    return [out_dir / filename, prov, report]


__all__ = ["EstablishmentsBuildError", "EstablishmentsInputs", "Home", "assign_councils", "build_establishments",
           "merge_registrations", "read_care_homes", "read_directory_homes", "read_dual_registrations"]

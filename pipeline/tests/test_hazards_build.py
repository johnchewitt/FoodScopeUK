"""Flood exposure (S45) on obviously synthetic extents and areas: councils "E…1", "W…9"."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import openpyxl
import pyogrio
import pytest
from shapely import Polygon, box, to_wkb

from foodscope_pipeline import hazards
from foodscope_pipeline.hazards import (
    FLAGS,
    HazardsBuildError,
    HazardsInputs,
    build_hazards,
    derive_area_flags,
)

from foodscope_pipeline.sources.ea_flood_counts import BAND_HEADS, FloodCountsError, read_flood_counts

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
CONFIG = Path(__file__).resolve().parents[1] / "foodscope_pipeline" / "config" / "hazard_sources.json"
WANTED = json.loads(CONFIG.read_text(encoding="utf-8"))["sources"][0]["layers"]
SNAPSHOT = "2026-12-31"

# Extents in BNG metres. The undefended 1 in 1,000 extent has a hole (an island) at x 5,000–6,000.
ISLAND = Polygon([(0, 0), (8_000, 0), (8_000, 1_000), (0, 1_000)],
                 [[(5_000, 100), (6_000, 100), (6_000, 900), (5_000, 900)]])
EXTENTS = {
    "defended_higher": [box(0, 0, 1_000, 1_000)],
    "defended_lower": [box(0, 0, 900, 1_000), box(1_000, 0, 2_000, 1_000)],
    "undefended_higher": [box(0, 0, 4_000, 1_000)],
    "undefended_lower": [ISLAND],
}
# a1: every extent. a2: likelier defended extent only (not nested). a3: rarer with defences, both
# without. a4: undefended only. a5: on the island, dry. w1: Welsh, in every extent (edge artefact).
AREAS = {
    "code": ["E01000001", "E01000002", "E01000003", "E01000004", "E01000005", "W01000001"],
    "x": [200, 950, 1_500, 3_000, 5_500, 300],
    "y": [500, 500, 500, 500, 500, 200],
    "population": [100, 200, 300, 400, 500, 50],
    "council": [0, 0, 1, 1, 1, 2],
}
COUNCILS = ["E09000001", "E08000002", "W06000009"]


def make_extents(tmp: Path, rename: dict[str, str] | None = None, crs: str = "EPSG:27700") -> Path:
    path = tmp / "extents.gdb"
    for i, w in enumerate(WANTED):
        geoms = np.array([to_wkb(g) for g in EXTENTS[w["id"]]], dtype=object)
        pyogrio.raw.write(path, geoms, [np.array(["river"] * len(geoms), dtype=object)], ["Flood_source"],
                          layer=(rename or {}).get(w["layer"], w["layer"]), driver="OpenFileGDB", crs=crs,
                          geometry_type="MultiPolygon", promote_to_multi=True, append=i > 0)
    return path


@pytest.fixture
def scenario(tmp_path: Path) -> Path:
    folder = tmp_path / "scenario"
    folder.mkdir()
    (folder / "closure-gb.json").write_text(json.dumps(
        {"schemaVersion": 1, "part": "gb", "councils": COUNCILS, "areas": AREAS}))
    return folder


HOMES = {"Alpha": (10, 20, 30, 40), "Beta": (0, 0, 5, 0)}


def make_counts(homes: dict[str, tuple[int, ...]] = HOMES, household: float = 2.5, stated: float | None = None,
                editions: tuple[str, str] = ("202612", "202612"), omit: tuple[str, ...] = ()) -> bytes:
    """The Agency's ZIP of two workbooks, laid out as published, with obviously synthetic councils."""
    total = tuple(sum(h[i] for h in homes.values()) for i in range(4))
    rows = [*homes.items(), ("TOTAL", total)]

    def workbook(about: str, lines: list[tuple]) -> bytes:
        book = openpyxl.Workbook()
        book.active.append((about,))
        sheet = book.create_sheet("LA")
        for line in lines:
            sheet.append(line)
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()

    people = [("PEOPLE AT RISK BY LOCAL AUTHORITY",), (), (None, *BAND_HEADS)]
    people += [(n, *(v * household for v in h), sum(h) * household) for n, h in rows]
    people += [("PERCENTAGE OF PEOPLE AT RISK BY LOCAL AUTHORITY",), (), (None, *(f"{h} %" for h in BAND_HEADS))]
    people += [(n, *(v / 10 for v in h), sum(h) / 10) for n, h in rows]
    kinds = [("PROPERTIES AT RISK BY LOCAL AUTHORITY - BREAKDOWN BY PROPERTY TYPE",), (), (None, "High Risk"),
             (None, *("Residential", "Non-residential", "Unclassified") * 4)]
    kinds += [(n, *(x for v in h for x in (v, 7, 7))) for n, h in rows if n not in omit]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(f"DATA/RoFRS_PeopleAtRisk_v{editions[0]}.xlsx",
                   workbook(f"times the average household size of {stated or household:.2f}, as reported", people))
        z.writestr(f"DATA/RoFRS_PropertiesAtRisk_v{editions[1]}.xlsx", workbook("about", kinds))
    return out.getvalue()


CODES = {"Alpha": "E09000001", "Beta": "E08000002"}


def read_counts(tmp: Path, codes: dict[str, str] = CODES, **over: object) -> dict:
    path = tmp / "counts.zip"
    path.write_bytes(make_counts(**over))
    return read_flood_counts(path, codes)


@pytest.fixture
def inputs(tmp_path: Path, scenario: Path) -> HazardsInputs:
    body, found = derive_area_flags(str(make_extents(tmp_path)), scenario, WANTED)
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "areas.csv").write_bytes(body)
    (raw / "index.json").write_text(json.dumps({"files": [
        {"id": "ea.rs_extents.areas", "file": "areas.csv", "sourceId": "S45", "found": found,
         "url": "https://example.invalid/x.gdb.zip", "sha256": hashlib.sha256(body).hexdigest(),
         "sourceSha256": "a" * 64, "retrievedAt": "2026-12-31T12:00:00Z"}]}))
    lad = tmp_path / "lad-indicators.json"
    lad.write_text(json.dumps({"councils": [
        {"code": "E09000001", "name": "Alpha", "nation": "England"},
        {"code": "E08000002", "name": "Beta", "nation": "England"},
        {"code": "W06000009", "name": "Gamma", "nation": "Wales"},
    ]}))
    counts = tmp_path / "counts"
    counts.mkdir()
    zipped = make_counts()
    (counts / "counts.zip").write_bytes(zipped)
    (counts / "index.json").write_text(json.dumps({"files": [
        {"id": "ea.rofrs_key_summary", "file": "counts.zip", "sourceId": "S46", "url": "https://example.invalid/c.zip",
         "sha256": hashlib.sha256(zipped).hexdigest(), "retrievedAt": "2027-01-02T12:00:00Z"}]}))
    return HazardsInputs(raw_folder=raw, counts_folder=counts, scenario_dir=scenario, lad_indicators=lad)


def build(tmp: Path, inputs: HazardsInputs) -> dict:
    build_hazards(SNAPSHOT, inputs, tmp / "out", tmp / "reports", SCHEMAS)
    return json.loads((tmp / "out" / "snapshots" / SNAPSHOT / "hazard" / "flood-exposure.json").read_text())


@pytest.mark.parametrize("batch", [1, 100])
def test_each_area_is_flagged_per_extent_whatever_the_batch(tmp_path: Path, scenario: Path, batch: int) -> None:
    body, found = derive_area_flags(str(make_extents(tmp_path)), scenario, WANTED, batch=batch)
    assert FLAGS == ("defended_higher", "defended_lower", "undefended_higher", "undefended_lower")
    # The island (a5) is in no extent, so it is not listed.
    assert body.decode().splitlines() == [
        "code,defended_higher,defended_lower,undefended_higher,undefended_lower",
        "E01000001,1,1,1,1", "E01000002,1,0,1,1", "E01000003,0,1,1,1", "E01000004,0,0,1,1", "W01000001,1,1,1,1"]
    assert found["layers"]["defended_lower"] == {
        "layer": "Rivers_1in1000_Sea_1in1000_Defended_Extents", "features": 2, "nullGeometries": 0}


def test_build_counts_each_state_of_the_defences(tmp_path: Path, inputs: HazardsInputs) -> None:
    doc = build(tmp_path, inputs)
    alpha, beta = (next(r for r in doc["councils"] if r["code"] == c) for c in ("E09000001", "E08000002"))
    # a2 is only in the likelier extent, and still counts in "any".
    assert alpha["defended"] == {"higher": {"areas": 2, "population": 300}, "any": {"areas": 2, "population": 300}}
    assert {k: v for k, v in beta.items() if k != "official"} == {
        "code": "E08000002", "areas": 3, "population": 1200,
        "defended": {"higher": {"areas": 0, "population": 0}, "any": {"areas": 1, "population": 300}},
        "undefended": {"higher": {"areas": 2, "population": 700}, "any": {"areas": 2, "population": 700}}}
    # The Welsh area is in neither the exposure nor the denominators.
    totals = doc["totals"]
    assert (totals["areas"], totals["population"], totals["outsideEngland"]) == (5, 1500, 1)
    assert totals["undefended"]["any"] == {"areas": 4, "population": 1000}
    assert totals["notNested"] == {"defended": 1, "undefended": 0}


def test_build_writes_a_sidecar_and_a_report_and_repeats_exactly(tmp_path: Path, inputs: HazardsInputs) -> None:
    build(tmp_path, inputs)
    out = tmp_path / "out" / "snapshots" / SNAPSHOT / "hazard"
    sidecar = json.loads((out / "flood-exposure.provenance.json").read_text())
    assert (sidecar["id"], sidecar["provenance"]) == ("hazard.flood_exposure", "derived")
    assert sidecar["sourceIds"] == ["S15", "S18", "S45", "S46"]
    qa = json.loads((tmp_path / "reports" / f"hazards-qa-{SNAPSHOT}.json").read_text())
    assert qa["councilsWithNoExposure"] == {"defended": 0, "undefended": 0}
    first = (out / "flood-exposure.json").read_bytes()
    build(tmp_path, inputs)
    assert (out / "flood-exposure.json").read_bytes() == first


def test_two_councils_are_recounted_another_way(tmp_path: Path, scenario: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hazards, "RECOUNT_COUNCILS", ("E08000002", "E07000145"))
    path = str(make_extents(tmp_path))
    _, found = derive_area_flags(path, scenario, WANTED)
    assert found["recount"] == {"E08000002": {"areas": 3, "defended_higher": 0, "defended_lower": 1,
                                              "undefended_higher": 2, "undefended_lower": 2}}
    monkeypatch.setattr(hazards, "recount_council", lambda p, layer, x, y: np.ones(len(x), dtype=bool))
    with pytest.raises(HazardsBuildError, match="recount of E08000002 disagrees"):
        derive_area_flags(path, scenario, WANTED)


def test_layer_names_may_differ_only_in_case_and_punctuation(tmp_path: Path, scenario: Path) -> None:
    name = WANTED[0]["layer"]
    path = make_extents(tmp_path, {name: name.lower().replace("_extents", "__extents")})
    derive_area_flags(str(path), scenario, WANTED)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(HazardsBuildError, match="not found once in the file; layers there"):
        derive_area_flags(str(make_extents(other, {name: "Rivers_1in30_Sea_1in30_Defended_Extents"})), scenario, WANTED)


def test_another_projection_is_refused(tmp_path: Path, scenario: Path) -> None:
    with pytest.raises(HazardsBuildError, match="expected EPSG:27700"):
        derive_area_flags(str(make_extents(tmp_path, crs="EPSG:4326")), scenario, WANTED)


@pytest.mark.parametrize("row", ["E01999999,1,0,0,0", "E01000001,1,0,0", "E01000001,2,0,0,0"])
def test_build_refuses_rows_it_does_not_recognise(tmp_path: Path, inputs: HazardsInputs, row: str) -> None:
    body = (",".join(("code", *FLAGS)) + "\n" + row + "\n").encode()
    (inputs.raw_folder / "areas.csv").write_bytes(body)
    with pytest.raises(HazardsBuildError, match="does not match index.json"):
        build(tmp_path, inputs)
    index = json.loads((inputs.raw_folder / "index.json").read_text())
    index["files"][0]["sha256"] = hashlib.sha256(body).hexdigest()
    (inputs.raw_folder / "index.json").write_text(json.dumps(index))
    with pytest.raises(HazardsBuildError, match="row not recognised"):
        build(tmp_path, inputs)


def test_build_needs_the_fetch_first(tmp_path: Path, inputs: HazardsInputs) -> None:
    missing = HazardsInputs(tmp_path / "missing", inputs.counts_folder, inputs.scenario_dir, inputs.lad_indicators)
    with pytest.raises(HazardsBuildError, match="run the fetch"):
        build(tmp_path, missing)


def test_build_carries_the_agencys_own_counts_beside_the_estimates(tmp_path: Path, inputs: HazardsInputs) -> None:
    doc = build(tmp_path, inputs)
    alpha = next(c for c in doc["councils"] if c["code"] == "E09000001")
    assert alpha["official"]["homes"] == {"high": 10, "medium": 20, "low": 30, "veryLow": 40}
    assert alpha["official"]["people"]["low"] == 75
    assert doc["official"] == {"product": "Risk of Flooding from Rivers and Sea - Key Summary Information",
                               "edition": "2026-12", "householdSize": 2.5}
    assert doc["totals"]["official"]["homes"]["low"] == 35
    assert doc["extentsRetrieved"] == "2026-12-31"
    qa = json.loads((tmp_path / "reports" / f"hazards-qa-{SNAPSHOT}.json").read_text())["againstOfficialCounts"]
    # Alpha: all 300 residents estimated exposed (100 %) against 6 % by the Agency; Very Low is kept apart.
    row = next(r for r in qa["councils"] if r["code"] == "E09000001")
    assert (row["official"], row["officialWithVeryLow"], row["defended"]) == (6.0, 10.0, 100.0)
    assert qa["defendedAgainstOfficial"]["councils"] == 2


def test_a_council_with_nobody_at_risk_may_be_left_out_of_the_properties_workbook(tmp_path: Path) -> None:
    counts = read_counts(tmp_path, homes={"Alpha": (1, 2, 3, 4), "Beta": (0, 0, 0, 0)}, omit=("Beta",))
    assert counts["councils"]["E08000002"]["homes"] == {"high": 0, "medium": 0, "low": 0, "veryLow": 0}
    with pytest.raises(FloodCountsError, match="same councils"):
        read_counts(tmp_path, omit=("Beta",))  # five homes at risk: a gap, not a zero


@pytest.mark.parametrize(("over", "message"), [
    ({"stated": 2.4}, "homes ×"),
    ({"editions": ("202612", "202609")}, "different editions"),
    ({"codes": {"Alpha": "E09000001"}}, "not recognised: Beta"),
    ({"codes": {**CODES, "Delta": "E07000009"}}, "councils missing"),
])
def test_the_agencys_workbooks_must_reconcile(tmp_path: Path, over: dict, message: str) -> None:
    with pytest.raises(FloodCountsError, match=message):
        read_counts(tmp_path, **over)

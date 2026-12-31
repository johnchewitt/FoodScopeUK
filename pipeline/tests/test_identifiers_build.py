"""build-identifiers on obviously synthetic counts: councils "E00000001", "S00000002", "N00000003"."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from foodscope_pipeline.identifiers import (
    IdentifiersBuildError,
    IdentifiersInputs,
    build_identifiers,
)

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
SNAPSHOT = "2026-12-29"


def make_raw(tmp: Path, uprn_rows: str = "council,count\nE00000001,3\nS00000002,2\n",
             unassigned: int = 1, streets: int = 4) -> Path:
    folder = tmp / "raw" / "os-identifiers" / SNAPSHOT
    folder.mkdir(parents=True)
    (folder / "uprn-council-counts.csv").write_text(uprn_rows)
    (folder / "usrn-council-counts.csv").write_text("council,count\nE00000001,2\nS00000002,1\n")
    (folder / "uprn-schema.json").write_text(json.dumps(
        {"rows": 6, "assigned": 5, "unassigned": unassigned}))
    (folder / "usrn-schema.json").write_text(json.dumps(
        {"usrnLayer": "openUSRN", "layers": {"openUSRN": {"features": streets}}}))
    (folder / "index.json").write_text(json.dumps({"files": [
        {"id": "os.uprn_council_counts", "file": "uprn-council-counts.csv",
         "sourceUrl": "https://example.invalid/uprn", "sourceFile": "osopenuprn_202611_csv.zip", "sourceMd5": "a" * 32,
         "sha256": "b" * 64, "retrievedAt": "2026-12-29T12:00:00Z"},
        {"id": "os.usrn_council_counts", "file": "usrn-council-counts.csv",
         "sourceUrl": "https://example.invalid/usrn", "sourceFile": "osopenusrn_202612_gpkg.zip", "sourceMd5": "c" * 32,
         "sha256": "d" * 64, "retrievedAt": "2026-12-29T12:30:00Z"},
    ]}))
    return folder


def make_lad(tmp: Path) -> Path:
    path = tmp / "lad-indicators.json"
    path.write_text(json.dumps({"councils": [
        {"code": "E00000001", "name": "Alpha", "nation": "England"},
        {"code": "S00000002", "name": "Beta", "nation": "Scotland"},
        {"code": "N00000003", "name": "Gamma", "nation": "Northern Ireland"},
    ]}))
    return path


def test_build_writes_counts_sidecar_and_report(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(raw_folder=make_raw(tmp_path), lad_indicators=make_lad(tmp_path))
    written = build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    out_dir = tmp_path / "out" / "snapshots" / SNAPSHOT / "identifiers"
    doc = json.loads((out_dir / "council-identifier-counts.json").read_text())
    assert doc["councils"] == [{"code": "E00000001", "uprns": 3, "usrns": 2},
                               {"code": "S00000002", "uprns": 2, "usrns": 1}]
    assert doc["totals"] == {"uprns": 6, "uprnsAssigned": 5, "uprnsUnassigned": 1,
                             "usrns": 4, "usrnsAssigned": 3, "usrnsUnassigned": 1}
    assert doc["editions"] == {"uprns": "2026-11", "usrns": "2026-12"}
    assert doc["notCovered"]["codes"] == ["N00000003"]
    sidecar = json.loads((out_dir / "council-identifier-counts.provenance.json").read_text())
    assert sidecar["id"] == "identifiers.council_counts"
    assert sidecar["sourceIds"] == ["S39", "S40"]
    assert sidecar["provenance"] == "derived"
    assert "Scottish Local Government" in sidecar["attribution"]
    assert sidecar["retrieval"]["retrievedAt"] == "2026-12-29T12:30:00Z"
    qa = json.loads((tmp_path / "reports" / f"identifiers-qa-{SNAPSHOT}.json").read_text())
    assert qa["byNation"]["England"] == {"uprns": 3, "usrns": 2, "councils": 1}
    assert qa["independentRecount"] == "not run (gate G20)"
    assert len(written) == 3

    # Deterministic: a rerun writes byte-identical output.
    first = (out_dir / "council-identifier-counts.json").read_bytes()
    build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    assert (out_dir / "council-identifier-counts.json").read_bytes() == first


def test_build_rejects_unreconciled_totals(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(raw_folder=make_raw(tmp_path, unassigned=9),
                               lad_indicators=make_lad(tmp_path))
    with pytest.raises(IdentifiersBuildError, match="does not reconcile"):
        build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)


def test_build_rejects_a_stray_council(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(
        raw_folder=make_raw(tmp_path, uprn_rows="council,count\nE00000001,3\nS00000002,2\nX99999999,1\n"),
        lad_indicators=make_lad(tmp_path))
    with pytest.raises(IdentifiersBuildError, match="absent from lad-indicators"):
        build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)


def test_build_rejects_a_gb_council_without_counts(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(raw_folder=make_raw(tmp_path, uprn_rows="council,count\nE00000001,5\n"),
                               lad_indicators=make_lad(tmp_path))
    with pytest.raises(IdentifiersBuildError, match="without counts"):
        build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)


def test_build_needs_the_fetch_first(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(raw_folder=tmp_path / "missing", lad_indicators=make_lad(tmp_path))
    with pytest.raises(IdentifiersBuildError, match="fetch-identifiers"):
        build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)


def write_recount(folder: Path, uprn: int = 3, md5: str = "a" * 32, problems: tuple[str, ...] = ()) -> None:
    (folder / "independent-recount.json").write_text(json.dumps({
        "problems": list(problems), "uprnFile": {"md5": md5}, "usrnFile": {"md5": "c" * 32},
        "councils": {"E00000001": {"name": "Alpha", "uprn": {"pipeline": uprn, "recount": uprn},
                                   "usrn": {"pipeline": 2, "whollyInside": 1, "anyVertexInside": 3}}}}))


def test_build_carries_a_passed_recount_into_the_report(tmp_path: Path) -> None:
    folder = make_raw(tmp_path)
    write_recount(folder)
    build_identifiers(SNAPSHOT, IdentifiersInputs(folder, make_lad(tmp_path)), tmp_path / "out",
                      tmp_path / "reports", SCHEMAS)
    qa = json.loads((tmp_path / "reports" / f"identifiers-qa-{SNAPSHOT}.json").read_text())
    assert qa["independentRecount"]["E00000001"]["uprn"]["recount"] == 3


@pytest.mark.parametrize(("recount", "message"), [
    ({"problems": ("E00000001 UPRN: 4 here, 3 in the pipeline",)}, "recount failed"),
    ({"md5": "f" * 32}, "another edition"),
    ({"uprn": 9}, "changed since the recount"),
])
def test_build_refuses_a_failed_or_stale_recount(tmp_path: Path, recount: dict, message: str) -> None:
    folder = make_raw(tmp_path)
    write_recount(folder, **recount)
    with pytest.raises(IdentifiersBuildError, match=message):
        build_identifiers(SNAPSHOT, IdentifiersInputs(folder, make_lad(tmp_path)), tmp_path / "out",
                          tmp_path / "reports", SCHEMAS)


def test_build_refuses_more_streets_than_the_file_holds(tmp_path: Path) -> None:
    inputs = IdentifiersInputs(raw_folder=make_raw(tmp_path, streets=2), lad_indicators=make_lad(tmp_path))
    with pytest.raises(IdentifiersBuildError, match="USRN accounting"):
        build_identifiers(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)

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
             unassigned: int = 1) -> Path:
    folder = tmp / "raw" / "os-identifiers" / SNAPSHOT
    folder.mkdir(parents=True)
    (folder / "uprn-council-counts.csv").write_text(uprn_rows)
    (folder / "usrn-council-counts.csv").write_text("council,count\nE00000001,2\nS00000002,1\n")
    (folder / "uprn-schema.json").write_text(json.dumps(
        {"rows": 6, "assigned": 5, "unassigned": unassigned}))
    (folder / "index.json").write_text(json.dumps({"files": [
        {"id": "os.uprn_council_counts", "file": "uprn-council-counts.csv",
         "sourceUrl": "https://example.invalid/uprn", "sourceMd5": "a" * 32,
         "sha256": "b" * 64, "retrievedAt": "2026-12-29T12:00:00Z"},
        {"id": "os.usrn_council_counts", "file": "usrn-council-counts.csv",
         "sourceUrl": "https://example.invalid/usrn", "sourceMd5": "c" * 32,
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
    assert doc["totals"] == {"uprns": 6, "uprnsAssigned": 5, "uprnsUnassigned": 1, "usrnsAssigned": 3}
    assert doc["notCovered"]["codes"] == ["N00000003"]
    sidecar = json.loads((out_dir / "council-identifier-counts.provenance.json").read_text())
    assert sidecar["id"] == "identifiers.council_counts"
    assert sidecar["sourceIds"] == ["S39", "S40"]
    assert sidecar["provenance"] == "derived"
    assert sidecar["retrieval"]["retrievedAt"] == "2026-12-29T12:30:00Z"
    qa = json.loads((tmp_path / "reports" / f"identifiers-qa-{SNAPSHOT}.json").read_text())
    assert qa["byNation"]["England"] == {"uprns": 3, "usrns": 2, "councils": 1}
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

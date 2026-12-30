"""Care-home build (S44) from a synthetic care directory with filters: "Home A".. by coordinates.

The CQC directory John provided (no coordinates) is tested in test_cqc_directory.py.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from foodscope_pipeline.establishments import (
    EstablishmentsBuildError,
    EstablishmentsInputs,
    build_establishments,
    read_care_homes,
)

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
BFE_DIR = Path(__file__).resolve().parents[1] / "raw" / "ons-lad-boundaries" / "may-2025-uk-bfe-v2"
SNAPSHOT = "2026-12-29"

HEADER = "Location Name,Location Postal Code,Location Latitude,Location Longitude,Care home?,Care homes beds\n"
# Real-boundary coordinates: Westminster (E09000033) and Manchester (E08000003); one non-home,
# one with no coordinates, one in the sea.
ROWS = (
    "Home A,SW1A 1AA,51.5010,-0.1416,Y,20\n"
    "Home B,SW1A 2AA,51.5035,-0.1276,Y,15\n"
    "Home C,M1 1AA,53.4794,-2.2453,Y,30\n"
    "Home G,M1 1AB,53.4795,-2.2450,Y,\n"
    "Clinic D,M1 2AA,53.4800,-2.2400,N,\n"
    "Home E,ZZ1 1ZZ,,,Y,10\n"
    "Home F,ZZ2 2ZZ,54.0000,-10.0000,Y,5\n"
)


def make_provided(tmp: Path, body: str = HEADER + ROWS) -> Path:
    folder = tmp / "cqc-provided" / "december-2026"
    folder.mkdir(parents=True)
    path = folder / "care-directory.csv"
    path.write_text(body, encoding="utf-8")
    (folder / "index.json").write_text(json.dumps({"files": [
        {"id": "cqc.care_directory", "file": "care-directory.csv", "bytes": len(body.encode()),
         "sha256": hashlib.sha256(body.encode()).hexdigest(), "licence": "Open Government Licence v3.0",
         "url": "https://example.invalid/care-directory.csv", "receivedAt": "2026-12-29T12:00:00Z",
         "edition": "december-2026"},
    ]}))
    return folder


def make_lad(tmp: Path) -> Path:
    path = tmp / "lad-indicators.json"
    rows = [{"code": "E09000033", "name": "Westminster", "nation": "England", "population": 1000},
            {"code": "E08000003", "name": "Manchester", "nation": "England", "population": 1000}]
    # Every other English council, so the builder's full list has somewhere to put zeros.
    path.write_text(json.dumps({"councils": rows}))
    return path


def test_read_care_homes_finds_columns_and_accounts(tmp_path: Path) -> None:
    folder = make_provided(tmp_path)
    data = read_care_homes(folder / "care-directory.csv")
    assert data["schema"]["fieldsUsed"]["beds"] == "Care homes beds"
    assert data["schema"]["rows"] == 7
    assert data["schema"]["notCareHome"] == 1
    assert data["schema"]["careHomes"] == 6  # E has no coordinates: kept, counted as unassigned
    assert data["schema"]["rejects"] == {"no_coordinates": 1}


def test_read_care_homes_rejects_a_missing_column(tmp_path: Path) -> None:
    folder = make_provided(tmp_path, "Location Name,Care home?\nHome A,Y\n")
    with pytest.raises(EstablishmentsBuildError, match="lacks columns"):
        read_care_homes(folder / "care-directory.csv")


@pytest.mark.skipif(not BFE_DIR.is_dir(), reason="BFE boundaries not in the raw cache")
def test_build_counts_homes_and_beds_per_council(tmp_path: Path) -> None:
    inputs = EstablishmentsInputs(provided_dir=make_provided(tmp_path), bfe_dir=BFE_DIR,
                                  lad_indicators=make_lad(tmp_path))
    written = build_establishments(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    out_dir = tmp_path / "out" / "snapshots" / SNAPSHOT / "establishments"
    doc = json.loads((out_dir / "care-homes.json").read_text())
    assert doc["basis"] == "coordinates"
    by_code = {r["code"]: r for r in doc["authorities"]}
    assert by_code["E09000033"]["careHomes"] == 2 and by_code["E09000033"]["beds"] == 35
    assert by_code["E09000033"]["tier"] == "council"
    assert by_code["E08000003"]["careHomes"] == 2 and by_code["E08000003"]["beds"] == 30
    t = doc["totals"]
    assert (t["careHomes"], t["assigned"], t["unassigned"]) == (6, 4, 2)  # E has no coordinates, F is in the sea
    assert (t["beds"], t["bedsUnknown"]) == (65, 1)  # Home G's blank is unknown, not zero
    assert t["nursing"] is None  # no nursing column in this fixture
    sidecar = json.loads((out_dir / "care-homes.provenance.json").read_text())
    assert sidecar["id"] == "establishments.care_homes"
    assert sidecar["sourceIds"] == ["S44", "S14", "S18"]
    assert len(written) == 3

    # Deterministic rerun.
    first = (out_dir / "care-homes.json").read_bytes()
    build_establishments(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    assert (out_dir / "care-homes.json").read_bytes() == first

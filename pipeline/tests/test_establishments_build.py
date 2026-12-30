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
from foodscope_pipeline.sources import cqc_directory as cqc

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
BFE_DIR = Path(__file__).resolve().parents[1] / "raw" / "ons-lad-boundaries" / "may-2025-uk-bfe-v2"
SNAPSHOT = "2026-12-29"
ROOT = Path(__file__).resolve().parents[2]
LAD = ROOT / "public/data/snapshots/2026-10-24/local/lad-indicators.json"
MYE = ROOT / "pipeline/raw/ons/2026-10-24/mye25tablesuk.xlsx"

COLUMNS = {c: "" for c in cqc.FILTERS_KEPT}


def home(n: int, name: str, postcode: str, lat: str, lon: str, beds: str, authority: str) -> dict[str, str]:
    return {**COLUMNS, cqc.F_ID: f"1-{n}", cqc.F_NAME: name, cqc.F_POSTCODE: postcode, cqc.F_LAT: lat,
            cqc.F_LON: lon, cqc.F_BEDS: beds, cqc.F_AUTHORITY: authority, cqc.F_PROVIDER: f"P{n}",
            cqc.F_CARE_HOME: "Y", cqc.F_DORMANT: "N", cqc.F_RESIDENTIAL: "Y"}


# Real-boundary coordinates: Westminster (E09000033) and Manchester (E08000003); one with no
# coordinates, one in the sea, one without a bed number.
HOMES = [
    home(1, "Home A", "SW1A 1AA", "51.5010", "-0.1416", "20", "Westminster"),
    {**home(2, "Home B", "SW1A 2AA", "51.5035", "-0.1276", "15", "Westminster"), cqc.F_NURSING: "Y"},
    {**home(3, "Home C", "M1 1AA", "53.4794", "-2.2453", "30", "Manchester"), cqc.F_DORMANT: "Y"},
    home(4, "Home G", "M1 1AB", "53.4795", "-2.2450", "", "Manchester"),
    home(5, "Home E", "ZZ1 1ZZ", "", "", "10", ""),
    home(6, "Home F", "ZZ2 2ZZ", "54.0000", "-10.0000", "5", ""),
]


def make_provided(tmp: Path, homes: list[dict[str, str]] = HOMES) -> Path:
    folder = tmp / "cqc-provided" / "december-2026"
    folder.mkdir(parents=True)
    files = {
        "cqc.care_directory": ("homes.csv", cqc._csv(cqc.FILTERS_KEPT, [list(h.values()) for h in homes])),
        "cqc.dual_registrations": ("dual.csv", cqc._csv(cqc.DUAL_KEPT, [])),
    }
    entries = []
    for item_id, (name, body) in files.items():
        (folder / name).write_bytes(body)
        entries.append({"id": item_id, "file": name, "bytes": len(body), "edition": "december-2026",
                        "sha256": hashlib.sha256(body).hexdigest(), "receivedAt": "2026-12-29T12:00:00Z"})
    (folder / "index.json").write_text(json.dumps({"files": entries}))
    return folder


def test_read_care_homes_accounts_for_missing_coordinates_and_beds(tmp_path: Path) -> None:
    data = read_care_homes(make_provided(tmp_path) / "homes.csv")
    assert data["schema"]["rows"] == len(data["homes"]) == 6
    assert data["schema"]["rejects"] == {"no_coordinates": 1}
    assert [h.beds for h in data["homes"]] == [20, 15, 30, None, 10, 5]


def test_read_care_homes_refuses_a_missing_column(tmp_path: Path) -> None:
    path = tmp_path / "homes.csv"
    path.write_text("Location Name,Care home?\nHome A,Y\n")
    with pytest.raises(EstablishmentsBuildError, match="lacks columns"):
        read_care_homes(path)


@pytest.mark.skipif(not BFE_DIR.is_dir(), reason="BFE boundaries not in the raw cache")
def test_build_counts_homes_and_beds_per_council(tmp_path: Path) -> None:
    inputs = EstablishmentsInputs(provided_dir=make_provided(tmp_path), bfe_dir=BFE_DIR,
                                  lad_indicators=LAD, mye_workbook=MYE)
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
    assert (t["nursing"], t["dormant"]) == (1, 1)  # dormant homes are in the count, and named beside it
    sidecar = json.loads((out_dir / "care-homes.provenance.json").read_text())
    assert sidecar["id"] == "establishments.care_homes"
    assert sidecar["sourceIds"] == ["S44", "S14", "S18"]
    assert len(written) == 3

    # Deterministic rerun.
    first = (out_dir / "care-homes.json").read_bytes()
    build_establishments(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    assert (out_dir / "care-homes.json").read_bytes() == first


@pytest.mark.skipif(not BFE_DIR.is_dir(), reason="BFE boundaries not in the raw cache")
def test_build_stops_when_homes_fall_outside_the_authority_cqc_names(tmp_path: Path) -> None:
    """Swapped or shifted coordinates would otherwise pass as plausible council counts."""
    astray = [{**h, cqc.F_AUTHORITY: "Leeds"} for h in HOMES[:2]]
    inputs = EstablishmentsInputs(provided_dir=make_provided(tmp_path, astray), bfe_dir=BFE_DIR,
                                  lad_indicators=LAD, mye_workbook=MYE)
    with pytest.raises(EstablishmentsBuildError, match="outside the authority CQC names"):
        build_establishments(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)

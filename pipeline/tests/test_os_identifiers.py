"""OS identifier counting (S39, S40) on obviously synthetic data: councils "A" and "B"."""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyogrio
import pytest
import shapely
from shapely import LineString, box, to_wkb

from foodscope_pipeline.sources.ons_files import OnsFetchError
from foodscope_pipeline.sources.ons_lad import Councils
from foodscope_pipeline.sources.os_identifiers import (
    EXTRACT_REPORT_FILE,
    UPRN_COUNTS_FILE,
    UPRN_SCHEMA_FILE,
    USRN_COUNTS_FILE,
    USRN_SCHEMA_FILE,
    CouncilCounter,
    fetch_identifiers,
    pick_download,
    read_uprn_chunks,
    write_counts,
)

FIXED = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)


def councils() -> Councils:
    # Two synthetic square councils in BNG metres: A = x 0–10 km, B = x 10–20 km.
    return Councils(codes=["A", "B"], names=["Alpha", "Beta"], names_welsh=[None, None],
                    geoms=np.array([box(0, 0, 10_000, 10_000), box(10_000, 0, 20_000, 10_000)], dtype=object))


# (uprn, x, y, council it should land in; None = unassigned)
POINTS = [
    (1, 5_000, 5_000, "A"),
    (2, 5_001, 5_001, "A"),
    (3, 15_000, 5_000, "B"),
    (4, 50_000, 50_000, None),  # outside both: unassigned, never dropped silently
]


def test_council_counter_counts_and_accounts() -> None:
    c = CouncilCounter(councils())
    assignment = c.add(np.array([p[1] for p in POINTS], dtype=float),
                       np.array([p[2] for p in POINTS], dtype=float))
    assert c.counts.tolist() == [2, 1]
    assert c.unassigned == 1
    assert c.total == 4
    assert assignment.tolist() == [0, 0, 1, -1]


def make_uprn_zip(tmp: Path) -> Path:
    # The real file starts with a UTF-8 BOM (found by the first Actions run, 29 Dec 2026).
    body = "\ufeffUPRN,X_COORDINATE,Y_COORDINATE,LATITUDE,LONGITUDE\n" + "".join(
        f"{u},{x},{y},0,0\n" for u, x, y, _ in POINTS)
    zpath = tmp / "osopenuprn_csv.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("osopenuprn.csv", body)
    return zpath


def test_read_uprn_chunks_finds_fields_and_rows(tmp_path: Path) -> None:
    chunks = list(read_uprn_chunks(make_uprn_zip(tmp_path)))
    assert len(chunks) == 1
    schema, uprns, x, y = chunks[0]
    assert schema["fieldsUsed"] == {"uprn": "UPRN", "x": "X_COORDINATE", "y": "Y_COORDINATE"}
    assert uprns.tolist() == [1, 2, 3, 4]
    assert x.tolist() == [5_000, 5_001, 15_000, 50_000]


def test_read_uprn_chunks_rejects_a_missing_column(tmp_path: Path) -> None:
    zpath = tmp_path / "bad.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("bad.csv", "UPRN,EASTING,NORTHING\n1,2,3\n")
    with pytest.raises(OnsFetchError, match="lacks fields"):
        list(read_uprn_chunks(zpath))


def test_pick_download_needs_the_gb_entry() -> None:
    with pytest.raises(OnsFetchError, match="no GB CSV entry"):
        pick_download([{"format": "GeoPackage", "area": "GB"}], "CSV", "OS Open UPRN")


def test_write_counts_is_deterministic(tmp_path: Path) -> None:
    body = write_counts(tmp_path / "c.csv", ["A", "B"], np.array([2, 1]))
    assert body == b"council,count\nA,2\nB,1\n"


def make_usrn_gpkg(tmp: Path) -> Path:
    gpkg = tmp / "osopenusrn.gpkg"
    lines = [LineString([(1_000, 1_000), (2_000, 1_000)]),    # A
             LineString([(12_000, 1_000), (13_000, 1_000)]),  # B
             LineString([(90_000, 90_000), (91_000, 90_000)])]  # unassigned
    geoms = np.array([to_wkb(line) for line in lines], dtype=object)
    data = [np.array([10, 20, 30], dtype=np.int64)]
    pyogrio.raw.write(gpkg, geoms, data, ["usrn"], layer="openUSRN", driver="GPKG",
                      crs="EPSG:27700", geometry_type="LineString")
    return gpkg


def listing(zpath: Path, fmt: str) -> list[dict]:
    body = zpath.read_bytes()
    return [{"md5": hashlib.md5(body).hexdigest(), "size": len(body), "format": fmt, "area": "GB",  # noqa: S324
             "url": f"https://example.invalid/{zpath.name}", "fileName": zpath.name}]


def test_fetch_identifiers_counts_both_products(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    uprn_zip = make_uprn_zip(src)
    usrn_gpkg = make_usrn_gpkg(src)
    listings = {
        "OpenUPRN": listing(uprn_zip, "CSV"),
        "OpenUSRN": listing(usrn_gpkg, "GeoPackage"),
        "LIDS": [{"md5": "0", "size": 0, "format": "CSV", "area": "GB",
                  "url": "https://example.invalid/lids.zip", "fileName": "lids.zip"}],
    }

    def fake_get_json(url: str) -> bytes:
        product = url.rsplit("/", 2)[-2]
        return json.dumps(listings[product]).encode()

    def fake_download(url: str, target: Path) -> None:
        target.write_bytes((src / url.rsplit("/", 1)[-1]).read_bytes())

    raw = tmp_path / "raw"
    folder = fetch_identifiers("2026-12-29", raw, councils(), download=fake_download,
                               get_json=fake_get_json, measure_extracts=True, now=lambda: FIXED)

    assert (folder / UPRN_COUNTS_FILE).read_text() == "council,count\nA,2\nB,1\n"
    assert (folder / USRN_COUNTS_FILE).read_text() == "council,count\nA,1\nB,1\n"
    uprn_schema = json.loads((folder / UPRN_SCHEMA_FILE).read_text())
    assert uprn_schema["rows"] == 4
    assert uprn_schema["unassigned"] == 1
    usrn_schema = json.loads((folder / USRN_SCHEMA_FILE).read_text())
    assert usrn_schema["usrnLayer"] == "openUSRN"
    report = json.loads((folder / EXTRACT_REPORT_FILE).read_text())
    assert set(report["bytesByCouncil"]) == {"A", "B"}
    assert report["totalBytes"] > 0
    index = json.loads((folder / "index.json").read_text())
    ids = {e["id"] for e in index["files"]}
    assert {"os.open_uprn_downloads", "os.open_usrn_downloads", "os.open_lids_downloads",
            "os.uprn_schema", "os.uprn_council_counts", "os.usrn_schema", "os.usrn_council_counts",
            "os.uprn_extract_sizes"} <= ids
    for entry in index["files"]:
        if entry["id"].startswith("os.uprn") or entry["id"].startswith("os.usrn"):
            assert entry["derived"] is True
            assert entry["sourceMd5"]

    # Incremental: a second run with a failing downloader finds everything cached.
    def failing_download(url: str, target: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError("nothing should be downloaded on a cached rerun")

    fetch_identifiers("2026-12-29", raw, councils(), download=failing_download,
                      get_json=fake_get_json, measure_extracts=True, now=lambda: FIXED)


def test_fetch_identifiers_rejects_a_checksum_mismatch(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    uprn_zip = make_uprn_zip(src)
    bad = listing(uprn_zip, "CSV")
    bad[0]["md5"] = "0" * 32
    listings = {"OpenUPRN": bad, "OpenUSRN": listing(make_usrn_gpkg(src), "GeoPackage"),
                "LIDS": bad}

    def fake_get_json(url: str) -> bytes:
        return json.dumps(listings[url.rsplit("/", 2)[-2]]).encode()

    def fake_download(url: str, target: Path) -> None:
        target.write_bytes((src / url.rsplit("/", 1)[-1]).read_bytes())

    with pytest.raises(OnsFetchError, match="md5"):
        fetch_identifiers("2026-12-29", tmp_path / "raw", councils(), download=fake_download,
                          get_json=fake_get_json, now=lambda: FIXED)

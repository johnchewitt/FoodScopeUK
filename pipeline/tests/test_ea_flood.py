"""EA flood fetch (S45): the shipped source, the G22 guard, unpacking and the fetch on synthetic files."""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyogrio
import pytest
from shapely import box, to_wkb

from foodscope_pipeline.hazards import FLAGS
from foodscope_pipeline.sources.ea_flood import (
    download_filename,
    fetch_hazards,
    load_sources,
    probe_vector,
    unpack_vector,
    unverified,
)
from foodscope_pipeline.sources.ons_files import OnsFetchError

FIXED = datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
CONFIG = Path(__file__).resolve().parents[1] / "foodscope_pipeline" / "config" / "hazard_sources.json"
URL = "https://example.invalid/api/file/download?fileDataSetId=0&fileName=extents.gdb.zip"


def write_layer(path: Path, layer: str, driver: str = "OpenFileGDB", append: bool = False) -> None:
    pyogrio.raw.write(path, np.array([to_wkb(box(0, 0, 1, 1))], dtype=object), [np.array(["river"], dtype=object)],
                      ["Flood_source"], layer=layer, driver=driver, crs="EPSG:27700",
                      geometry_type="MultiPolygon", promote_to_multi=True, append=append)


def zipped_gdb(tmp: Path, prefix: str) -> Path:
    gdb = tmp / "made.gdb"
    write_layer(gdb, "A")
    write_layer(gdb, "B", append=True)
    out = tmp / "extents.gdb.zip"
    with zipfile.ZipFile(out, "w") as z:
        for f in sorted(gdb.iterdir()):
            z.write(f, prefix + f.name)
    return out


def test_shipped_config_enables_one_national_source_with_a_recorded_route() -> None:
    sources = load_sources(CONFIG)
    assert [(s["id"], s["sourceId"]) for s in sources] == [("ea.rs_extents", "S45")]
    assert unverified(sources) == []
    assert download_filename(sources[0]["downloadUrl"]).endswith("present_day.gdb.zip")
    assert sorted(x["id"] for x in sources[0]["layers"]) == sorted(FLAGS)
    for x in sources[0]["layers"]:
        assert x["id"] == f"{x['defences']}_{x['likelihood']}"
        assert x["defences"].capitalize() in x["layer"].split("_")
        assert ("1in1000" in x["layer"]) == (x["likelihood"] == "lower")


def make_config(tmp: Path, url: str | None = URL) -> Path:
    path = tmp / "hazard_sources.json"
    path.write_text(json.dumps({"sources": [
        {"id": "ea.rs_extents", "sourceId": "S45", "title": "Extents (synthetic)",
         "licence": "Open Government Licence v3.0", "downloadUrl": url, "format": "FileGDB", "enabled": True},
        {"id": "ea.off", "sourceId": "S43", "title": "Disabled", "licence": "x", "downloadUrl": None, "enabled": False},
    ]}))
    return path


def test_fetch_refuses_while_a_route_is_unverified(tmp_path: Path) -> None:
    with pytest.raises(OnsFetchError, match="G22"):
        fetch_hazards("2026-12-31", tmp_path, make_config(tmp_path, None), derive=lambda p, s: (b"", {}))


def test_download_filename_reads_the_platforms_query() -> None:
    assert download_filename(URL) == "extents.gdb.zip"
    assert download_filename("https://example.invalid/a/b%20c.gpkg?x=1") == "b c.gpkg"
    assert download_filename("https://example.invalid/d?fileName=../../etc/x.zip") == "x.zip"
    with pytest.raises(OnsFetchError):
        download_filename("https://example.invalid/")


# The Environment Agency's own geodatabase zips hold the tables at the top level, with no folder.
@pytest.mark.parametrize("prefix", ["", "extents.gdb/", "data/extents.gdb/"])
def test_a_zipped_geodatabase_opens_with_or_without_its_folder(tmp_path: Path, prefix: str) -> None:
    archive = zipped_gdb(tmp_path, prefix)
    (tmp_path / "out").mkdir()
    found = probe_vector(str(unpack_vector(archive, tmp_path / "out")))
    assert sorted(found["layers"]) == ["A", "B"]
    assert "27700" in found["layers"]["A"]["crs"]


def test_a_zipped_geopackage_opens_and_an_ambiguous_zip_is_refused(tmp_path: Path) -> None:
    gpkg = tmp_path / "one.gpkg"
    write_layer(gpkg, "A", driver="GPKG")
    archive = tmp_path / "x.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.write(gpkg, "in/one.gpkg")
        z.writestr("in/readme.txt", "x")
    (tmp_path / "out").mkdir()
    assert list(probe_vector(str(unpack_vector(archive, tmp_path / "out")))["layers"]) == ["A"]
    with zipfile.ZipFile(archive, "a") as z:
        z.write(gpkg, "in/two.gpkg")
    with pytest.raises(OnsFetchError, match="expected one vector dataset"):
        unpack_vector(archive, tmp_path)


def test_fetch_keeps_the_derivation_and_the_checksum_not_the_file(tmp_path: Path) -> None:
    archive = zipped_gdb(tmp_path, "")
    seen: list[tuple[str, str]] = []

    def download(url: str, target: Path) -> None:
        target.write_bytes(archive.read_bytes())

    def derive(path: str, source: dict) -> tuple[bytes, dict]:
        seen.append((Path(path).name, source["id"]))
        return b"code\n", {"layers": {}}

    config = make_config(tmp_path)
    folder = fetch_hazards("2026-12-31", tmp_path / "raw", config, derive, download, lambda: FIXED)
    index = {e["id"]: e for e in json.loads((folder / "index.json").read_text())["files"]}
    assert seen == [("extents.gdb", "ea.rs_extents")]
    assert sorted(index) == ["ea.rs_extents.areas", "ea.rs_extents.schema", "ea.rs_extents.source"]
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert index["ea.rs_extents.source"]["sha256"] == index["ea.rs_extents.areas"]["sourceSha256"] == sha
    assert sorted(f.name for f in folder.iterdir()) == [
        "ea.rs_extents-areas.csv", "ea.rs_extents-schema.json", "index.json"]

    # Incremental: a rerun downloads nothing.
    def failing(url: str, target: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError("nothing should be downloaded on a cached rerun")

    fetch_hazards("2026-12-31", tmp_path / "raw", config, derive, failing, lambda: FIXED)


def test_a_failed_derivation_still_records_what_the_file_holds(tmp_path: Path) -> None:
    archive = zipped_gdb(tmp_path, "")

    def derive(path: str, source: dict) -> tuple[bytes, dict]:
        raise RuntimeError("layer not found")

    config = make_config(tmp_path)
    with pytest.raises(RuntimeError, match="layer not found"):
        fetch_hazards("2026-12-31", tmp_path / "raw", config, derive,
                      lambda url, target: target.write_bytes(archive.read_bytes()), lambda: FIXED)
    folder = tmp_path / "raw" / "ea" / "2026-12-31"
    assert sorted(json.loads((folder / "ea.rs_extents-schema.json").read_text())["layers"]) == ["A", "B"]
    assert not (folder / "ea.rs_extents-areas.csv").exists()

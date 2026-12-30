"""EA flood fetch (S42–S43): the G22 guard and the fetch on synthetic files."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyogrio
import pytest
from shapely import box, to_wkb

from foodscope_pipeline.sources import ea_flood
from foodscope_pipeline.sources.ea_flood import fetch_hazards, load_sources, unverified
from foodscope_pipeline.sources.ons_files import OnsFetchError

FIXED = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)
CONFIG = Path(__file__).resolve().parents[1] / "foodscope_pipeline" / "config" / "hazard_sources.json"


def test_shipped_config_is_honest_about_g22() -> None:
    sources = load_sources(CONFIG)
    # RoFRS is enabled but its route is deliberately unverified until gate G22 clears.
    assert [s["id"] for s in sources] == ["ea.rofrs"]
    assert unverified(sources) == ["ea.rofrs"]


def test_fetch_refuses_while_a_route_is_unverified(tmp_path: Path) -> None:
    with pytest.raises(OnsFetchError, match="G22"):
        fetch_hazards("2026-12-29", tmp_path, CONFIG, now=lambda: FIXED)


def make_config(tmp: Path, url: str) -> Path:
    path = tmp / "hazard_sources.json"
    path.write_text(json.dumps({"sources": [
        {"id": "ea.rofrs", "sourceId": "S43", "title": "RoFRS (synthetic)", "licence": "Open Government Licence v3.0",
         "downloadUrl": url, "format": "GPKG", "enabled": True},
    ]}))
    return path


def test_fetch_records_schema_and_data(tmp_path: Path) -> None:
    gpkg = tmp_path / "rofrs.gpkg"
    pyogrio.raw.write(gpkg, np.array([to_wkb(box(0, 0, 1, 1))], dtype=object),
                      [np.array(["High"], dtype=object)], ["prob_4band"], layer="rofrs",
                      driver="GPKG", crs="EPSG:27700", geometry_type="Polygon")

    def fake_download(url: str, target: Path) -> None:
        target.write_bytes(gpkg.read_bytes())

    config = make_config(tmp_path, "https://example.invalid/rofrs.gpkg")
    folder = fetch_hazards("2026-12-29", tmp_path / "raw", config, download=fake_download, now=lambda: FIXED)
    index = json.loads((folder / "index.json").read_text())
    ids = {e["id"] for e in index["files"]}
    assert {"ea.rofrs.schema", "ea.rofrs.data"} <= ids
    schema = json.loads((folder / "ea.rofrs-schema.json").read_text())
    assert schema["layers"]["rofrs"]["features"] == 1
    assert "27700" in schema["layers"]["rofrs"]["crs"]

    # Incremental: a rerun downloads nothing.
    def failing_download(url: str, target: Path) -> None:  # pragma: no cover - must not run
        raise AssertionError("nothing should be downloaded on a cached rerun")

    fetch_hazards("2026-12-29", tmp_path / "raw", config, download=failing_download, now=lambda: FIXED)


def test_a_file_too_large_to_commit_keeps_its_derivation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The national file is over GitHub's limit: what is kept must be enough to build the figures."""
    gpkg = tmp_path / "rofrs.gpkg"
    pyogrio.raw.write(gpkg, np.array([to_wkb(box(0, 0, 1, 1))], dtype=object),
                      [np.array(["High"], dtype=object)], ["prob_4band"], layer="rofrs",
                      driver="GPKG", crs="EPSG:27700", geometry_type="Polygon")
    monkeypatch.setattr(ea_flood, "COMMIT_LIMIT_BYTES", 10)
    config = make_config(tmp_path, "https://example.invalid/rofrs.gpkg")

    def fake_download(url: str, target: Path) -> None:
        target.write_bytes(gpkg.read_bytes())

    with pytest.raises(OnsFetchError, match="over the commit limit"):
        fetch_hazards("2026-12-29", tmp_path / "raw", config, download=fake_download, now=lambda: FIXED)
    folder = fetch_hazards("2026-12-29", tmp_path / "raw", config, download=fake_download, now=lambda: FIXED,
                           derive=lambda path: (b"code,band\nE01000001,High\n", {"bandField": "prob_4band"}))
    index = {e["id"]: e for e in json.loads((folder / "index.json").read_text())["files"]}
    assert not (folder / "rofrs.gpkg").exists()
    assert index["ea.rofrs.too_large"]["sourceId"] == "S43"
    bands = index["ea.rofrs.area_bands"]
    assert bands["sourceSha256"] == index["ea.rofrs.too_large"]["sha256"]
    assert bands["found"] == {"bandField": "prob_4band"}
    assert (folder / bands["file"]).read_text() == "code,band\nE01000001,High\n"

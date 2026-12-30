"""Flood exposure build (S43) on obviously synthetic extents and areas: councils "E…1", "W…9"."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pyogrio
import pytest
from shapely import box, to_wkb

from foodscope_pipeline.hazards import (
    HazardsBuildError,
    HazardsInputs,
    band_areas,
    build_hazards,
    derive_area_bands,
)

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
SNAPSHOT = "2026-12-29"

# Extents in BNG metres: High over x 0–1,000, Low over x 500–2,000 (overlaps High).
EXTENTS = [("High", box(0, 0, 1_000, 1_000)), ("Low", box(500, 0, 2_000, 1_000))]
# Small areas: a1 in High only, a2 in both bands, a3 in Low only, a4 dry, w1 Welsh in High (border artefact).
AREAS = {
    "code": ["E01000001", "E01000002", "E01000003", "E01000004", "W01000001"],
    "x": [200, 700, 1_500, 9_000, 300],
    "y": [500, 500, 500, 500, 200],
    "population": [100, 200, 300, 400, 50],
    "council": [0, 0, 1, 1, 2],
}
COUNCILS = ["E09000001", "E08000002", "W06000009"]


def make_extents_gpkg(tmp: Path) -> Path:
    gpkg = tmp / "rofrs.gpkg"
    geoms = np.array([to_wkb(g) for _, g in EXTENTS], dtype=object)
    data = [np.array([b for b, _ in EXTENTS], dtype=object)]
    pyogrio.raw.write(gpkg, geoms, data, ["prob_4band"], layer="rofrs", driver="GPKG",
                      crs="EPSG:27700", geometry_type="Polygon")
    return gpkg


def make_raw(tmp: Path, gpkg: Path) -> Path:
    folder = tmp / "raw" / "ea" / SNAPSHOT
    folder.mkdir(parents=True)
    target = folder / gpkg.name
    target.write_bytes(gpkg.read_bytes())
    (folder / "index.json").write_text(json.dumps({"files": [
        {"id": "ea.rofrs.data", "file": gpkg.name, "sourceId": "S43",
         "url": "https://example.invalid/rofrs.gpkg", "sha256": "a" * 64,
         "retrievedAt": "2026-12-29T12:00:00Z"},
    ]}))
    return folder


def make_scenario(tmp: Path) -> Path:
    folder = tmp / "scenario"
    folder.mkdir()
    (folder / "closure-gb.json").write_text(json.dumps(
        {"schemaVersion": 1, "part": "gb", "councils": COUNCILS, "areas": AREAS}))
    return folder


def make_lad(tmp: Path) -> Path:
    path = tmp / "lad-indicators.json"
    path.write_text(json.dumps({"councils": [
        {"code": "E09000001", "name": "Alpha", "nation": "England"},
        {"code": "E08000002", "name": "Beta", "nation": "England"},
        {"code": "W06000009", "name": "Gamma", "nation": "Wales"},
    ]}))
    return path


@pytest.mark.parametrize("batch", [1, 100])
def test_band_areas_takes_the_most_severe_band_once_whatever_the_batch(tmp_path: Path, batch: int) -> None:
    found = band_areas(str(make_extents_gpkg(tmp_path)), np.array(AREAS["x"], dtype=float),
                       np.array(AREAS["y"], dtype=float), batch=batch)
    assert found["severest"] == ["High", "High", "Low", None, "High"]
    assert found["multiBand"] == 1  # a2 sits in High and Low, counted once
    assert found["bands"] == ["High", "Low"]
    assert found["features"] == 2


def test_build_writes_exposure_sidecar_and_report(tmp_path: Path) -> None:
    inputs = HazardsInputs(raw_folder=make_raw(tmp_path, make_extents_gpkg(tmp_path)),
                           scenario_dir=make_scenario(tmp_path), lad_indicators=make_lad(tmp_path))
    written = build_hazards(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    out_dir = tmp_path / "out" / "snapshots" / SNAPSHOT / "hazard"
    doc = json.loads((out_dir / "flood-exposure.json").read_text())
    assert doc["bandField"] == "prob_4band"
    assert doc["bands"] == ["High", "Low"]
    by_code = {r["code"]: r["bands"] for r in doc["councils"]}
    assert by_code["E09000001"] == {"High": {"areas": 2, "population": 300}}
    assert by_code["E08000002"] == {"Low": {"areas": 1, "population": 300}}
    # Denominators cover England's areas only, like the exposure (the Welsh area is not in them).
    assert doc["totals"] == {"smallAreas": 4, "population": 1000, "flagged": 3, "multiBand": 1,
                             "outsideEngland": 1}
    beta = next(r for r in doc["councils"] if r["code"] == "E08000002")
    assert (beta["areas"], beta["population"]) == (2, 700)
    sidecar = json.loads((out_dir / "flood-exposure.provenance.json").read_text())
    assert sidecar["id"] == "hazard.flood_exposure"
    assert sidecar["provenance"] == "derived"
    assert "S43" in sidecar["sourceIds"]
    qa = json.loads((tmp_path / "reports" / f"hazards-qa-{SNAPSHOT}.json").read_text())
    assert qa["bands"]["High"] == {"councils": 1, "areas": 2, "population": 300}
    assert len(written) == 3

    # Deterministic rerun.
    first = (out_dir / "flood-exposure.json").read_bytes()
    build_hazards(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    assert (out_dir / "flood-exposure.json").read_bytes() == first


def test_build_from_the_committed_derivation_equals_the_build_from_the_file(tmp_path: Path) -> None:
    gpkg, scenario, lad = make_extents_gpkg(tmp_path), make_scenario(tmp_path), make_lad(tmp_path)
    from_file = HazardsInputs(raw_folder=make_raw(tmp_path, gpkg), scenario_dir=scenario, lad_indicators=lad)
    build_hazards(SNAPSHOT, from_file, tmp_path / "a", tmp_path / "reports", SCHEMAS)

    body, found = derive_area_bands(str(gpkg), scenario)
    folder = tmp_path / "derived"
    folder.mkdir()
    (folder / "bands.csv").write_bytes(body)
    (folder / "index.json").write_text(json.dumps({"files": [
        {"id": "ea.rofrs.area_bands", "file": "bands.csv", "sourceId": "S43", "found": found,
         "url": "https://example.invalid/rofrs.zip", "sha256": hashlib.sha256(body).hexdigest(),
         "sourceSha256": "a" * 64, "retrievedAt": "2026-12-29T12:00:00Z"}]}))
    derived = HazardsInputs(raw_folder=folder, scenario_dir=scenario, lad_indicators=lad)
    build_hazards(SNAPSHOT, derived, tmp_path / "b", tmp_path / "reports", SCHEMAS)
    rel = Path("snapshots") / SNAPSHOT / "hazard" / "flood-exposure.json"
    assert (tmp_path / "a" / rel).read_bytes() == (tmp_path / "b" / rel).read_bytes()


def test_build_rejects_an_unknown_band(tmp_path: Path) -> None:
    gpkg = tmp_path / "bad.gpkg"
    pyogrio.raw.write(gpkg, np.array([to_wkb(box(0, 0, 1, 1))], dtype=object),
                      [np.array(["Extreme"], dtype=object)], ["prob_4band"], layer="rofrs",
                      driver="GPKG", crs="EPSG:27700", geometry_type="Polygon")
    inputs = HazardsInputs(raw_folder=make_raw(tmp_path, gpkg), scenario_dir=make_scenario(tmp_path),
                           lad_indicators=make_lad(tmp_path))
    with pytest.raises(HazardsBuildError, match="band values not in"):
        build_hazards(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)


def test_build_needs_the_fetch_first(tmp_path: Path) -> None:
    inputs = HazardsInputs(raw_folder=tmp_path / "missing", scenario_dir=make_scenario(tmp_path),
                           lad_indicators=make_lad(tmp_path))
    with pytest.raises(HazardsBuildError, match="fetch-hazards"):
        build_hazards(SNAPSHOT, inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)

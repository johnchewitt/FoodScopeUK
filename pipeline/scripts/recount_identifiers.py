"""Gate G20: recount OS Open UPRN and OS Open USRN for a few councils, without pipeline code.

ONLINE (GitHub Actions only: the build sandbox cannot reach OS). Downloads both source files again,
checks them against the committed OS listings, and compares its own counts with the committed ones:

- **UPRN:** every point inside the council, by an even-odd edge crossing test written here (the
  pipeline uses GEOS). The two counts must be equal.
- **USRN:** the pipeline counts a street where one point on its line falls. This check does not copy
  that rule. It counts streets with every vertex inside the council (the least the count can be) and
  streets with any vertex inside (the most). The pipeline's count must lie between them.
- **Whole files:** row totals, and whether any identifier appears twice.

- **Attribution:** the licence and read-me files inside each download, copied to `source-licences.json`,
  because OS states the required wording there.

Writes `independent-recount.json` beside the counts; exits 1 if any check fails.
Nothing is imported from `foodscope_pipeline`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import tempfile
import urllib.request
import zipfile
from array import array
from pathlib import Path

import numpy as np
import pyogrio
import shapely

COUNCILS = {
    "E07000145": "Great Yarmouth",
    "E08000003": "Manchester",
    "S12000049": "Glasgow City",
    "W06000015": "Cardiff",
}


def edges(geom: shapely.Geometry) -> tuple[np.ndarray, np.ndarray]:
    """Start and end points of every ring edge (outer rings and holes alike: even-odd rule)."""
    starts, ends = [], []
    for part in shapely.get_parts(geom):
        for ring in (part.exterior, *part.interiors):
            c = shapely.get_coordinates(ring)
            starts.append(c[:-1])
            ends.append(c[1:])
    return np.concatenate(starts), np.concatenate(ends)


def inside(geom: shapely.Geometry, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Even-odd test: how many edges lie to the right of each point at its height."""
    result = np.zeros(len(x), dtype=bool)
    minx, miny, maxx, maxy = geom.bounds
    near = np.flatnonzero((x >= minx) & (x <= maxx) & (y >= miny) & (y <= maxy))
    order = near[np.argsort(y[near], kind="stable")]
    px, py = x[order], y[order]
    odd = np.zeros(len(order), dtype=bool)
    a, b = edges(geom)
    low = np.where((a[:, 1] <= b[:, 1])[:, None], a, b)
    high = np.where((a[:, 1] <= b[:, 1])[:, None], b, a)
    first = np.searchsorted(py, low[:, 1], side="left")
    last = np.searchsorted(py, high[:, 1], side="left")
    for i in np.flatnonzero(last > first):
        s = slice(first[i], last[i])
        t = (py[s] - low[i, 1]) / (high[i, 1] - low[i, 1])
        odd[s] ^= px[s] < low[i, 0] + t * (high[i, 0] - low[i, 0])
    result[order] = odd
    return result


def read_boundaries(folder: Path) -> dict[str, shapely.Geometry]:
    zips = sorted(folder.glob("*.zip"))
    if len(zips) != 1:
        raise SystemExit(f"{folder}: expected one zip, found {zips}")
    with zipfile.ZipFile(zips[0]) as z:
        root = {n.split("/")[0] for n in z.namelist() if ".gdb/" in n}.pop()
    path = f"/vsizip/{zips[0]}/{root}"
    layer = pyogrio.list_layers(path)[0][0]
    meta, _, wkb, fields = pyogrio.raw.read(path, layer=layer, columns=["LAD25CD"])
    if "27700" not in str(meta["crs"]):
        raise SystemExit(f"boundaries are in {meta['crs']}, not EPSG:27700")
    return {str(c): shapely.from_wkb(g) for c, g in zip(fields[0], wkb, strict=True) if str(c) in COUNCILS}


def source(folder: Path, listing: str, fmt: str, local: str | None, tmp: Path) -> tuple[Path, dict]:
    item = next(i for i in json.loads((folder / listing).read_text()) if i["format"] == fmt and i["area"] == "GB")
    path = Path(local) if local else tmp / item["fileName"]
    if not local:
        req = urllib.request.Request(item["url"], headers={"User-Agent": "foodscope-uk recount"})
        with urllib.request.urlopen(req, timeout=600) as res, path.open("wb") as out:
            while chunk := res.read(1 << 20):
                out.write(chunk)
    h = hashlib.md5()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != item["md5"]:
        raise SystemExit(f"{path.name}: md5 {h.hexdigest()}, the OS listing says {item['md5']}")
    return path, {"file": item["fileName"], "md5": item["md5"], "bytes": path.stat().st_size}


def read_uprn(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ids, xs, ys = array("q"), array("d"), array("d")
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(name) as f:
            head = f.readline().decode("utf-8-sig").strip().replace('"', "").split(",")
            if head[:3] != ["UPRN", "X_COORDINATE", "Y_COORDINATE"]:
                raise SystemExit(f"unexpected UPRN header {head}")
            for line in f:
                p = line.split(b",", 3)
                ids.append(int(p[0]))
                xs.append(float(p[1]))
                ys.append(float(p[2]))
    return np.frombuffer(ids, dtype=np.int64), np.frombuffer(xs), np.frombuffer(ys)


def notices(path: Path) -> dict:
    """What the zip holds, and the text of its small non-data files (licence, read-me)."""
    with zipfile.ZipFile(path) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        text = {i.filename: z.read(i).decode("utf-8-sig", errors="replace") for i in files
                if i.file_size < 50_000 and i.filename.lower().endswith((".txt", ".md", ".html", ".csv"))}
        return {"zip": path.name, "members": {i.filename: i.file_size for i in files}, "text": text}


def committed(path: Path) -> dict[str, int]:
    return {r["council"]: int(r["count"]) for r in csv.DictReader(io.StringIO(path.read_text()))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path, help="pipeline/raw/os-identifiers/<snapshot>")
    ap.add_argument("boundaries", type=Path, help="folder holding the BFE boundary zip")
    ap.add_argument("--uprn-zip", help="local copy, instead of downloading")
    ap.add_argument("--usrn-zip", help="local copy, instead of downloading")
    args = ap.parse_args()

    shapes = read_boundaries(args.boundaries)
    if set(shapes) != set(COUNCILS):
        raise SystemExit(f"boundaries lack {set(COUNCILS) - set(shapes)}")
    uprn_counts = committed(args.folder / "uprn-council-counts.csv")
    usrn_counts = committed(args.folder / "usrn-council-counts.csv")
    uprn_schema = json.loads((args.folder / "uprn-schema.json").read_text())
    rows = {code: {"name": name} for code, name in COUNCILS.items()}
    problems: list[str] = []

    with tempfile.TemporaryDirectory() as t:
        path, uprn_source = source(args.folder, "os-open-uprn-downloads.json", "CSV", args.uprn_zip, Path(t))
        licences = {"S39": notices(path)}
        ids, x, y = read_uprn(path)
        uprn_file = {**uprn_source, "rows": len(ids), "distinct": int(len(np.unique(ids)))}
        if len(ids) != uprn_schema["rows"]:
            problems.append(f"UPRN rows: {len(ids)} here, {uprn_schema['rows']} in uprn-schema.json")
        for code, geom in shapes.items():
            n = int(inside(geom, x, y).sum())
            rows[code]["uprn"] = {"recount": n, "pipeline": uprn_counts[code]}
            if n != uprn_counts[code]:
                problems.append(f"{code} UPRN: {n} here, {uprn_counts[code]} in the pipeline")
        del ids, x, y

        path, usrn_source = source(args.folder, "os-open-usrn-downloads.json", "GeoPackage", args.usrn_zip, Path(t))
        licences["S40"] = notices(path)
        with zipfile.ZipFile(path) as z:
            gpkg = z.extract(next(n for n in z.namelist() if n.lower().endswith(".gpkg")), t)
        layers = [str(n) for n, _ in pyogrio.list_layers(gpkg)]
        layer = next(n for n in layers if "usrn" in n.lower())
        info = pyogrio.read_info(gpkg, layer=layer)
        field = next(f for f in info["fields"] if f.lower() == "usrn")
        _, _, wkb, fields = pyogrio.raw.read(gpkg, layer=layer, columns=[field])
        geoms = shapely.from_wkb(wkb)
        empty = int((shapely.is_missing(geoms) | shapely.is_empty(geoms)).sum())
        usrn_file = {**usrn_source, "layer": layer, "rows": len(geoms), "distinct": len(set(fields[0].tolist())),
                     "withoutGeometry": empty, "assignedByPipeline": sum(usrn_counts.values())}
        xy, owner = shapely.get_coordinates(geoms, return_index=True)
        vertices = np.bincount(owner, minlength=len(geoms))
        for code, geom in shapes.items():
            hits = np.bincount(owner[inside(geom, xy[:, 0], xy[:, 1])], minlength=len(geoms))
            least, most = int(((hits == vertices) & (vertices > 0)).sum()), int((hits > 0).sum())
            rows[code]["usrn"] = {"whollyInside": least, "anyVertexInside": most, "pipeline": usrn_counts[code]}
            if not least <= usrn_counts[code] <= most:
                problems.append(f"{code} USRN: pipeline {usrn_counts[code]} is outside {least} to {most}")

    for label, f in (("UPRN", uprn_file), ("USRN", usrn_file)):
        if f["distinct"] != f["rows"]:
            problems.append(f"{label}: {f['rows']} rows but {f['distinct']} distinct identifiers")

    doc = {"gate": "G20", "method": "pipeline/scripts/recount_identifiers.py (no pipeline code)",
           "uprnFile": uprn_file, "usrnFile": usrn_file, "councils": rows, "problems": problems}
    (args.folder / "independent-recount.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    (args.folder / "source-licences.json").write_text(json.dumps(licences, indent=2, sort_keys=True) + "\n")
    print(json.dumps(doc, indent=2))
    for p in problems:
        print(f"::error::{p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

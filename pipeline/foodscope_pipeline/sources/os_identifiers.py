"""S39–S41 OS Open Identifiers (GB): UPRN and USRN counts per council (online, GitHub Actions).

OS Open UPRN (S39, CSV, about 40 million rows) and OS Open USRN (S40, GeoPackage, about 1.6
million streets) are far too large to commit, so — as for OS Open Roads (S35, ADR-0028) — the
online step downloads each file to a temporary folder, checks its size and MD5 against the OS
Downloads API listing, and commits only derived, deterministic outputs:

- `os-open-uprn-downloads.json`, `os-open-usrn-downloads.json`, `os-open-lids-downloads.json`:
  the API listings (formats, areas, sizes, checksums). OS Open Linked Identifiers (S41) is listed
  and recorded only; its relationship files are processed by the stage that consumes them.
- `uprn-schema.json` / `usrn-schema.json`: the header or layers actually found in the file, with
  row totals — so the extraction can be checked against what OS publishes.
- `uprn-council-counts.csv` / `usrn-council-counts.csv`: addressable-property and street counts
  per council, assigned point-in-polygon against the full-resolution BFE council boundaries
  (EPSG:27700, the same edition that assigns stores, ADR-0020). A UPRN is counted in the council
  whose polygon contains its point; a USRN is counted where a point on its line falls. Points in
  no council (at sea, outside the boundary edition) are counted as unassigned, never dropped
  silently. Great Britain only: Northern Ireland's Pointer is not an open product.
- optionally `extract-size-report.json`: measured sizes of per-council UPRN extracts
  (gzipped CSV `uprn,x,y`), evidence for the Release 2 extract decision (ADR-0028). The extracts
  themselves are not committed.

Deterministic: same input files, same output bytes.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
import shutil
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import shapely

from foodscope_pipeline.sources.ons_files import OGL, USER_AGENT, OnsFetchError
from foodscope_pipeline.sources.ons_lad import Councils

logger = logging.getLogger(__name__)

DOWNLOADS_URL = "https://api.os.uk/downloads/v1/products/{product}/downloads"
PRODUCTS = {
    "uprn": {"product": "OpenUPRN", "format": "CSV", "sourceId": "S39",
             "listing": "os-open-uprn-downloads.json"},
    "usrn": {"product": "OpenUSRN", "format": "GeoPackage", "sourceId": "S40",
             "listing": "os-open-usrn-downloads.json"},
    "lids": {"product": "LIDS", "format": None, "sourceId": "S41",
             "listing": "os-open-lids-downloads.json"},
}
AREA = "GB"
UPRN_SCHEMA_FILE = "uprn-schema.json"
USRN_SCHEMA_FILE = "usrn-schema.json"
UPRN_COUNTS_FILE = "uprn-council-counts.csv"
USRN_COUNTS_FILE = "usrn-council-counts.csv"
EXTRACT_REPORT_FILE = "extract-size-report.json"
# Column candidates; the schema file records what was actually found (same pattern as S35).
UPRN_FIELD_CANDIDATES = ("uprn",)
X_FIELD_CANDIDATES = ("x_coordinate", "x")
Y_FIELD_CANDIDATES = ("y_coordinate", "y")
USRN_FIELD_CANDIDATES = ("usrn",)
USRN_LAYER_CANDIDATES = ("openUSRN", "open_usrn", "usrn")
CHUNK_ROWS = 1_000_000

Downloader = Callable[[str, Path], None]


def _download(url: str, target: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=600) as res, target.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(res, out, length=1 << 20)


def _get_json(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as res:  # noqa: S310
        return res.read()


def _md5(path: Path) -> str:
    h = hashlib.md5()  # noqa: S324 (OS publishes MD5 checksums)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pick_download(listing: list[dict], fmt: str, product: str) -> dict:
    """The GB entry of an OS Downloads listing in the wanted format."""
    for item in listing:
        if item.get("format") == fmt and item.get("area") == AREA:
            for key in ("url", "md5", "size", "fileName"):
                if key not in item:
                    raise OnsFetchError(f"{product} download list: entry without {key}: {item}")
            return item
    raise OnsFetchError(f"{product} download list has no {AREA} {fmt} entry")


def _first(names: list[str], candidates: tuple[str, ...]) -> str | None:
    lower = {n.lower(): n for n in names}
    for c in candidates:
        if c.lower() in lower:
            return lower[c.lower()]
    return None


class CouncilCounter:
    """Counts points per council by bulk point-in-polygon (EPSG:27700), chunk by chunk."""

    def __init__(self, councils: Councils) -> None:
        self.codes = councils.codes
        geoms = councils.geoms
        shapely.prepare(geoms)
        self._geoms = geoms
        self._tree = shapely.STRtree(geoms)
        self.counts = np.zeros(len(councils.codes), dtype=np.int64)
        self.unassigned = 0
        self.total = 0

    def add(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Count a chunk; returns each point's council index (-1 = unassigned)."""
        pts = shapely.points(np.column_stack([x, y]))
        pt_idx, poly_idx = self._tree.query(pts)
        hit = shapely.intersects(self._geoms[poly_idx], pts[pt_idx])
        assignment = np.full(len(pts), -1, dtype=np.int64)
        # Later writes win ties; ties are boundary-coincident points, counted once either way.
        assignment[pt_idx[hit]] = poly_idx[hit]
        found = assignment >= 0
        self.counts += np.bincount(assignment[found], minlength=len(self.codes))
        self.unassigned += int((~found).sum())
        self.total += len(pts)
        return assignment


def read_uprn_chunks(zip_path: Path) -> Iterator[tuple[dict, np.ndarray, np.ndarray, np.ndarray]]:
    """Stream the OS Open UPRN CSV zip: (schema, uprn, x, y) in chunks of CHUNK_ROWS."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise OnsFetchError(f"OS Open UPRN: expected one .csv in the zip, found {names}")
        with z.open(names[0]) as member:
            reader = csv.reader(io.TextIOWrapper(member, encoding="utf-8-sig", newline=""))
            header = next(reader)
            used = {
                "uprn": _first(header, UPRN_FIELD_CANDIDATES),
                "x": _first(header, X_FIELD_CANDIDATES),
                "y": _first(header, Y_FIELD_CANDIDATES),
            }
            missing = [k for k, v in used.items() if v is None]
            if missing:
                raise OnsFetchError(f"OS Open UPRN: header {header} lacks fields for {missing}")
            iu, ix, iy = header.index(used["uprn"]), header.index(used["x"]), header.index(used["y"])
            schema = {"file": names[0], "header": header, "fieldsUsed": used}
            uprns: list[int] = []
            xs: list[float] = []
            ys: list[float] = []
            for row in reader:
                uprns.append(int(row[iu]))
                xs.append(float(row[ix]))
                ys.append(float(row[iy]))
                if len(xs) >= CHUNK_ROWS:
                    yield schema, np.asarray(uprns, dtype=np.int64), np.asarray(xs), np.asarray(ys)
                    uprns, xs, ys = [], [], []
            if xs:
                yield schema, np.asarray(uprns, dtype=np.int64), np.asarray(xs), np.asarray(ys)


def probe_usrn(gpkg: str) -> dict:
    """Layers and fields of the USRN GeoPackage; records what was found (S35 pattern)."""
    import pyogrio

    layers = [str(name) for name, _ in pyogrio.list_layers(gpkg)]
    out: dict = {"layers": {}, "usrnLayer": None}
    for layer in layers:
        info = pyogrio.read_info(gpkg, layer=layer)
        out["layers"][layer] = {
            "features": int(info["features"]),
            "crs": str(info["crs"]),
            "geometryType": str(info["geometry_type"]),
            "fields": [{"name": str(n), "type": str(t)} for n, t in zip(info["fields"], info["dtypes"], strict=True)],
        }
    layer = next((n for n in layers if n.lower() in {c.lower() for c in USRN_LAYER_CANDIDATES}), None)
    if layer is None and len(layers) == 1:
        layer = layers[0]
    out["usrnLayer"] = layer
    if layer is not None:
        fields = [f["name"] for f in out["layers"][layer]["fields"]]
        out["fieldsUsed"] = {"usrn": _first(fields, USRN_FIELD_CANDIDATES)}
    return out


def count_usrns(gpkg: str, schema: dict, counter: CouncilCounter, batch: int = 400_000) -> None:
    """Count streets per council by a point on each line (EPSG:27700)."""
    import pyogrio

    layer = schema.get("usrnLayer")
    used = (schema.get("fieldsUsed") or {}).get("usrn")
    if layer is None or used is None:
        raise OnsFetchError(f"OS Open USRN: no usable layer/field; see {USRN_SCHEMA_FILE}")
    crs = schema["layers"][layer]["crs"]
    if "27700" not in crs:
        raise OnsFetchError(f"OS Open USRN: expected EPSG:27700, found {crs}")
    features = schema["layers"][layer]["features"]
    done = 0
    while done < features:
        _, _, wkb, _ = pyogrio.raw.read(gpkg, layer=layer, columns=[used], skip_features=done,
                                        max_features=batch)
        geoms = shapely.from_wkb(wkb)
        pts = shapely.point_on_surface(geoms)
        counter.add(shapely.get_x(pts), shapely.get_y(pts))
        done += len(wkb)
        if len(wkb) == 0:
            raise OnsFetchError(f"OS Open USRN: read stalled at {done} of {features} features")


def write_counts(path: Path, codes: list[str], counts: np.ndarray) -> bytes:
    body = "council,count\n" + "".join(f"{c},{int(n)}\n" for c, n in zip(codes, counts, strict=True))
    data = body.encode("utf-8")
    path.write_bytes(data)
    return data


class ExtractMeasurer:
    """Measures per-council UPRN extract sizes (gzipped CSV uprn,x,y) without keeping them."""

    def __init__(self, codes: list[str], tmp: Path) -> None:
        self.codes = codes
        self.tmp = tmp
        self._files = [gzip.open(tmp / f"{code}.csv.gz", "wt", encoding="utf-8", newline="") for code in codes]

    def add(self, assignment: np.ndarray, uprns: np.ndarray, x: np.ndarray, y: np.ndarray) -> None:
        for j in np.unique(assignment[assignment >= 0]):
            rows = np.flatnonzero(assignment == j)
            f = self._files[int(j)]
            for r in rows:
                f.write(f"{uprns[r]},{x[r]:.0f},{y[r]:.0f}\n")

    def report(self) -> dict:
        for f in self._files:
            f.close()
        sizes = {code: (self.tmp / f"{code}.csv.gz").stat().st_size for code in self.codes}
        ordered = dict(sorted(sizes.items()))
        return {
            "format": "gzipped CSV uprn,x,y (EPSG:27700, whole metres)",
            "totalBytes": int(sum(sizes.values())),
            "maxBytes": int(max(sizes.values())) if sizes else 0,
            "maxCouncil": max(sizes, key=lambda c: sizes[c]) if sizes else None,
            "bytesByCouncil": {k: int(v) for k, v in ordered.items()},
        }


def _entry(item_id: str, filename: str, body: bytes, url: str, source_id: str, description: str,
           now: datetime, **extra: object) -> dict:
    return {
        "id": item_id,
        "file": filename,
        "url": url,
        "sourceId": source_id,
        "licence": OGL,
        "description": description,
        **extra,
        "httpStatus": 200,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "retrievedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def fetch_identifiers(snapshot: str, raw_root: Path, councils: Councils,
                      download: Downloader = _download, get_json: Callable[[str], bytes] = _get_json,
                      measure_extracts: bool = False,
                      now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Path:
    """Download OS Open UPRN and USRN, count per council, commit derived files; incremental."""
    folder = raw_root / "os-identifiers" / snapshot
    folder.mkdir(parents=True, exist_ok=True)
    index_path = folder / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"files": []}
    done = {e["id"] for e in index["files"]}

    def record(entry: dict, body: bytes, filename: str) -> None:
        (folder / filename).write_bytes(body)
        index["files"] = [e for e in index["files"] if e["id"] != entry["id"]] + [entry]
        index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")

    listings: dict[str, list[dict]] = {}
    for key, spec in PRODUCTS.items():
        item_id = f"os.open_{key}_downloads"
        if item_id in done:
            listings[key] = json.loads((folder / spec["listing"]).read_text(encoding="utf-8"))
            continue
        url = DOWNLOADS_URL.format(product=spec["product"])
        body = get_json(url)
        listings[key] = json.loads(body)
        record(_entry(item_id, spec["listing"], body, url, spec["sourceId"],
                      f"OS Open {spec['product']}: OS Downloads API list of files "
                      "(formats, areas, sizes, checksums)", now(), json_kind="any"), body, spec["listing"])

    uprn_done = {"os.uprn_schema", "os.uprn_council_counts"} <= done \
        and (not measure_extracts or "os.uprn_extract_sizes" in done)
    usrn_done = {"os.usrn_schema", "os.usrn_council_counts"} <= done
    if uprn_done and usrn_done:
        logger.info("OS identifiers already cached in %s", folder)
        return folder

    # UPRN: stream the CSV zip, count per council, optionally measure extract sizes.
    if not uprn_done:
        _fetch_uprn(folder, listings["uprn"], councils, download, record, measure_extracts, now)
    if not usrn_done:
        _fetch_usrn(folder, listings["usrn"], councils, download, record, now)
    return folder


def _fetch_uprn(folder: Path, listing: list[dict], councils: Councils, download: Downloader,
                record: Callable[[dict, bytes, str], None], measure_extracts: bool,
                now: Callable[[], datetime]) -> None:
    item = pick_download(listing, PRODUCTS["uprn"]["format"], "OS Open UPRN")
    source = {"sourceFile": item["fileName"], "sourceBytes": item["size"], "sourceMd5": item["md5"],
              "sourceUrl": item["url"]}
    counter = CouncilCounter(councils)
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / item["fileName"]
        download(item["url"], zpath)
        size, md5 = zpath.stat().st_size, _md5(zpath)
        if size != item["size"] or md5 != item["md5"]:
            raise OnsFetchError(f"OS Open UPRN: downloaded {size} bytes, md5 {md5}; the list says "
                                f"{item['size']} bytes, md5 {item['md5']}")
        measurer = None
        if measure_extracts:
            (Path(tmp) / "extracts").mkdir()
            measurer = ExtractMeasurer(councils.codes, Path(tmp) / "extracts")
        schema: dict = {}
        for schema, uprns, x, y in read_uprn_chunks(zpath):
            assignment = counter.add(x, y)
            if measurer:
                measurer.add(assignment, uprns, x, y)
        schema = {**schema, "rows": counter.total, "assigned": counter.total - counter.unassigned,
                  "unassigned": counter.unassigned}
        schema_body = (json.dumps(schema, indent=2, sort_keys=True) + "\n").encode()
        record(_entry("os.uprn_schema", UPRN_SCHEMA_FILE, schema_body, item["url"], "S39",
                      "OS Open UPRN: header found in the CSV, row total and assignment accounting",
                      now(), derived=True, **source), schema_body, UPRN_SCHEMA_FILE)
        counts_body = write_counts(folder / UPRN_COUNTS_FILE, counter.codes, counter.counts)
        record(_entry("os.uprn_council_counts", UPRN_COUNTS_FILE, counts_body, item["url"], "S39",
                      "OS Open UPRN: addressable locations per council, point-in-polygon on the BFE "
                      "boundaries (EPSG:27700); GB only", now(), derived=True, **source),
               counts_body, UPRN_COUNTS_FILE)
        if measurer:
            report_body = (json.dumps(measurer.report(), indent=2, sort_keys=True) + "\n").encode()
            record(_entry("os.uprn_extract_sizes", EXTRACT_REPORT_FILE, report_body, item["url"], "S39",
                          "Measured sizes of per-council UPRN extracts (gzipped CSV uprn,x,y); the "
                          "extracts themselves are not committed (ADR-0028)", now(), derived=True, **source),
                   report_body, EXTRACT_REPORT_FILE)
    logger.info("OS Open UPRN: %d rows, %d unassigned", counter.total, counter.unassigned)


def _fetch_usrn(folder: Path, listing: list[dict], councils: Councils, download: Downloader,
                record: Callable[[dict, bytes, str], None], now: Callable[[], datetime]) -> None:
    # USRN: read the GeoPackage in batches, count a point on each street per council.
    item = pick_download(listing, PRODUCTS["usrn"]["format"], "OS Open USRN")
    source = {"sourceFile": item["fileName"], "sourceBytes": item["size"], "sourceMd5": item["md5"],
              "sourceUrl": item["url"]}
    usrn_counter = CouncilCounter(councils)
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / item["fileName"]
        download(item["url"], zpath)
        size, md5 = zpath.stat().st_size, _md5(zpath)
        if size != item["size"] or md5 != item["md5"]:
            raise OnsFetchError(f"OS Open USRN: downloaded {size} bytes, md5 {md5}; the list says "
                                f"{item['size']} bytes, md5 {item['md5']}")
        if zpath.suffix.lower() == ".zip":
            with zipfile.ZipFile(zpath) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".gpkg")]
            if len(names) != 1:
                raise OnsFetchError(f"OS Open USRN: expected one .gpkg in the zip, found {names}")
            gpkg = f"/vsizip/{zpath}/{names[0]}"
        else:
            gpkg = str(zpath)
        usrn_schema = probe_usrn(gpkg)
        schema_body = (json.dumps(usrn_schema, indent=2, sort_keys=True) + "\n").encode()
        record(_entry("os.usrn_schema", USRN_SCHEMA_FILE, schema_body, item["url"], "S40",
                      "OS Open USRN: layers and fields found in the GeoPackage", now(),
                      derived=True, **source), schema_body, USRN_SCHEMA_FILE)
        count_usrns(gpkg, usrn_schema, usrn_counter)
    counts_body = write_counts(folder / USRN_COUNTS_FILE, usrn_counter.codes, usrn_counter.counts)
    record(_entry("os.usrn_council_counts", USRN_COUNTS_FILE, counts_body, item["url"], "S40",
                  "OS Open USRN: streets per council by a point on each line, point-in-polygon on "
                  "the BFE boundaries (EPSG:27700); GB only", now(), derived=True, **source),
           counts_body, USRN_COUNTS_FILE)
    logger.info("OS Open USRN: %d streets, %d unassigned", usrn_counter.total, usrn_counter.unassigned)


__all__ = ["CouncilCounter", "ExtractMeasurer", "count_usrns", "fetch_identifiers", "pick_download",
           "probe_usrn", "read_uprn_chunks", "write_counts"]

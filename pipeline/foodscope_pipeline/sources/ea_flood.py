"""Environment Agency flood extents (England): fetch, probe and reduce (online, GitHub Actions).

The enabled source is S45, "Rivers and Sea defended and undefended flood risk extents - present
day": one national geodatabase ZIP under OGL v3.0, in EPSG:27700 (ADR-0029 and its amendment of
31 December 2026). `config/hazard_sources.json` records each source's page, download URL and layer
names from the publisher's own pages; nothing is guessed, and `fetch-hazards` refuses to run while
an enabled source has no `downloadUrl` (gate G22).

The national file is far too large to commit. `fetch-hazards` downloads it to a temporary folder,
records its size and sha256 (`<id>.source`) and the layers and fields actually found
(`<id>-schema.json`), then `derive` (hazards.derive_area_flags) reduces it to the flood extents each
small area's centroid falls in. Only that list is committed (`<id>-areas.csv`); `build-hazards`
reads it offline.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

from foodscope_pipeline.sources.ons_files import USER_AGENT, OnsFetchError

logger = logging.getLogger(__name__)

Downloader = Callable[[str, Path], None]
# Path of the vector file and its source entry → the derived CSV and what was found in the file.
Deriver = Callable[[str, dict], tuple[bytes, dict]]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, target: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=600) as res, target.open("wb") as out:  # noqa: S310
        shutil.copyfileobj(res, out, length=1 << 20)


def load_sources(config_path: Path) -> list[dict]:
    doc = json.loads(config_path.read_text(encoding="utf-8"))
    return [s for s in doc["sources"] if s.get("enabled")]


def unverified(sources: list[dict]) -> list[str]:
    """Enabled sources whose download route is not yet confirmed (gate G22)."""
    return [s["id"] for s in sources if not s.get("downloadUrl") or not s.get("format")]


def download_filename(url: str) -> str:
    """The file's name: the platform's download links carry it in `fileName`, not in the path."""
    parts = urlsplit(url)
    named = parse_qs(parts.query).get("fileName")
    name = PurePosixPath(named[0] if named else unquote(parts.path)).name
    if not name:
        raise OnsFetchError(f"no file name in {url}")
    return name


def unpack_vector(archive: Path, folder: Path) -> Path:
    """The one vector dataset in a downloaded file; a ZIP is unpacked into `folder`.

    A geodatabase is a folder of files. The Environment Agency zips those files with or without the
    `.gdb` folder around them, so the geodatabase is found by its tables, not by a folder name.
    """
    if not zipfile.is_zipfile(archive):
        return archive
    with zipfile.ZipFile(archive) as z:
        files = [n for n in z.namelist() if not n.endswith("/")]
        gdbs = sorted({str(PurePosixPath(n).parent) for n in files if n.lower().endswith(".gdbtable")})
        single = [n for n in files if n.lower().endswith((".gpkg", ".shp"))]
        if len(gdbs) + len(single) != 1:
            raise OnsFetchError(f"{archive.name}: expected one vector dataset in the zip, found {gdbs + single}")
        keep = (single[0].rsplit(".", 1)[0] + ".") if single else None
        target = folder / ("extents" if single else "extents.gdb")
        target.mkdir()
        for name in files:
            path = PurePosixPath(name)
            if name.startswith(keep) if keep else str(path.parent) == gdbs[0]:
                # Written under its bare name: a path inside the archive is never followed.
                with z.open(name) as src, (target / path.name).open("wb") as out:
                    shutil.copyfileobj(src, out, length=1 << 20)
    return target / PurePosixPath(single[0]).name if single else target


def probe_vector(path: str) -> dict:
    """Layers and fields of a vector file, as actually found (never assumed)."""
    import pyogrio

    layers = [str(name) for name, _ in pyogrio.list_layers(path)]
    out: dict = {"layers": {}}
    for layer in layers:
        info = pyogrio.read_info(path, layer=layer)
        out["layers"][layer] = {
            "features": int(info["features"]),
            "crs": str(info["crs"]),
            "geometryType": str(info["geometry_type"]),
            "fields": [{"name": str(n), "type": str(t)} for n, t in zip(info["fields"], info["dtypes"], strict=True)],
        }
    return out


def _entry(item_id: str, filename: str, body: bytes, source: dict, now: datetime, **extra: object) -> dict:
    return {
        "id": item_id,
        "file": filename,
        "url": source["downloadUrl"],
        "sourceId": source["sourceId"],
        "licence": source["licence"],
        "description": source["title"],
        **extra,
        "httpStatus": 200,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "retrievedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def fetch_hazards(snapshot: str, raw_root: Path, config_path: Path, derive: Deriver,
                  download: Downloader = _download,
                  now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> Path:
    """Download each enabled EA source, record its schema and sha256, keep its derivation; incremental.

    The schema is recorded before the derivation, so a file whose layers are not the ones expected
    still leaves a record of what it holds.

    Raises:
        OnsFetchError: while any enabled source's route is unverified (G22), so a run can never
        silently skip a source; or when the file is not one readable vector dataset.
    """
    sources = load_sources(config_path)
    if not sources:
        raise OnsFetchError(f"{config_path.name}: no enabled hazard sources")
    missing = unverified(sources)
    if missing:
        raise OnsFetchError(
            f"hazard sources not yet verified (gate G22, ADR-0029): {', '.join(sorted(missing))} — "
            f"record each downloadUrl and format in {config_path.name} from the publisher's page; "
            "nothing is guessed")

    folder = raw_root / "ea" / snapshot
    folder.mkdir(parents=True, exist_ok=True)
    index_path = folder / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"files": []}
    done = {e["id"] for e in index["files"]}

    def record(entry: dict, body: bytes | None = None) -> None:
        if body is not None:
            (folder / entry["file"]).write_bytes(body)
        index["files"] = [e for e in index["files"] if e["id"] != entry["id"]] + [entry]
        index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")

    for source in sources:
        sid = source["id"]
        if f"{sid}.areas" in done:
            logger.info("%s already cached", sid)
            continue
        with tempfile.TemporaryDirectory() as tmp:
            filename = download_filename(source["downloadUrl"])
            target = Path(tmp) / filename
            download(source["downloadUrl"], target)
            size, sha256 = target.stat().st_size, _sha256(target)
            logger.info("%s: fetched %d bytes, sha256 %s", sid, size, sha256)
            record({"id": f"{sid}.source", "file": filename, "url": source["downloadUrl"],
                    "sourceId": source["sourceId"], "licence": source["licence"], "bytes": size,
                    "sha256": sha256, "note": "not committed: too large; only its derivation is (ADR-0029)",
                    "retrievedAt": now().strftime("%Y-%m-%dT%H:%M:%SZ")})
            vector = str(unpack_vector(target, Path(tmp)))
            schema = (json.dumps(probe_vector(vector), indent=2, sort_keys=True) + "\n").encode()
            record(_entry(f"{sid}.schema", f"{sid}-schema.json", schema, source, now(), derived=True,
                          sourceBytes=size, sourceSha256=sha256), schema)
            areas, found = derive(vector, source)
            record(_entry(f"{sid}.areas", f"{sid}-areas.csv", areas, source, now(), derived=True,
                          sourceBytes=size, sourceSha256=sha256, found=found), areas)
    return folder


__all__ = ["Deriver", "download_filename", "fetch_hazards", "load_sources", "probe_vector",
           "unpack_vector", "unverified"]

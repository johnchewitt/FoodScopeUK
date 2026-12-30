"""S42–S43 Environment Agency flood extents (England): fetch and probe (online, GitHub Actions).

The EA publishes Risk of Flooding from Rivers and Sea (RoFRS) and the Flood Map for Planning
zones under OGL v3.0, in EPSG:27700, through the Defra Data Services Platform. The platform's
spatial downloads go through "download by area of interest", not a stable static URL, so each
source's national download route must be confirmed and recorded in
`config/hazard_sources.json` first (gate G22, ADR-0029). This module refuses to run while an
enabled source has no verified `downloadUrl` — endpoints are never guessed.

Once a URL is recorded, `fetch-hazards` downloads the file to a temporary folder, records its
sha256 and the layers and fields actually found (`<id>-schema.json`, the S35 candidates
pattern), and commits only the schema and the raw file when it is small enough to commit
(`COMMIT_LIMIT_BYTES`). A larger file, which the national RoFRS file will be, is processed before
the temporary folder is deleted: `derive` (hazards.derive_area_bands) finds each small area's most
severe band and only that list is committed (`<id>-area-bands.csv`), which `build-hazards` reads.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from foodscope_pipeline.sources.ons_files import USER_AGENT, OnsFetchError

logger = logging.getLogger(__name__)

# GitHub refuses files over 100 MB; stay well under it.
COMMIT_LIMIT_BYTES = 80 * 1024 * 1024

Downloader = Callable[[str, Path], None]
# Path of the vector file → the derived CSV and what was found in the file.
Deriver = Callable[[str], tuple[bytes, dict]]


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


def fetch_hazards(snapshot: str, raw_root: Path, config_path: Path, download: Downloader = _download,
                  now: Callable[[], datetime] = lambda: datetime.now(UTC), derive: Deriver | None = None) -> Path:
    """Download each verified EA source, record schema and sha256; incremental.

    Raises:
        OnsFetchError: while any enabled source's route is unverified (G22), so a run can never
        silently skip a source.
    """
    sources = load_sources(config_path)
    if not sources:
        raise OnsFetchError(f"{config_path.name}: no enabled hazard sources")
    missing = unverified(sources)
    if missing:
        raise OnsFetchError(
            f"hazard sources not yet verified (gate G22, ADR-0029): {', '.join(sorted(missing))} — "
            f"record each downloadUrl and format in {config_path.name} once confirmed on the "
            "Defra Data Services Platform; nothing is guessed")

    folder = raw_root / "ea" / snapshot
    folder.mkdir(parents=True, exist_ok=True)
    index_path = folder / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"files": []}
    done = {e["id"] for e in index["files"]}

    def record(entry: dict, body: bytes | None, filename: str) -> None:
        if body is not None:
            (folder / filename).write_bytes(body)
        index["files"] = [e for e in index["files"] if e["id"] != entry["id"]] + [entry]
        index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")

    import tempfile

    for source in sources:
        schema_id = f"{source['id']}.schema"
        data_id = f"{source['id']}.data"
        if schema_id in done and (data_id in done or f"{source['id']}.area_bands" in done):
            logger.info("%s already cached", source["id"])
            continue
        with tempfile.TemporaryDirectory() as tmp:
            filename = source["downloadUrl"].rsplit("/", 1)[-1].split("?")[0] or f"{source['id']}.bin"
            target = Path(tmp) / filename
            download(source["downloadUrl"], target)
            size, sha256 = target.stat().st_size, _sha256(target)
            vector_path = str(target)
            if filename.lower().endswith(".zip"):
                import zipfile

                with zipfile.ZipFile(target) as z:
                    inner = [n for n in z.namelist() if n.lower().endswith((".gpkg", ".shp"))]
                if len(inner) != 1:
                    raise OnsFetchError(f"{source['id']}: expected one .gpkg/.shp in the zip, found {inner}")
                vector_path = f"/vsizip/{target}/{inner[0]}"
            schema = probe_vector(vector_path)
            schema_body = (json.dumps(schema, indent=2, sort_keys=True) + "\n").encode()
            record(_entry(schema_id, f"{source['id']}-schema.json", schema_body, source,
                          now(), derived=True, sourceBytes=size),
                   schema_body, f"{source['id']}-schema.json")
            if size <= COMMIT_LIMIT_BYTES:
                body = target.read_bytes()
                record(_entry(data_id, filename, body, source, now()), body, filename)
            else:
                if derive is None:
                    raise OnsFetchError(f"{source['id']}: {size} bytes is over the commit limit and no "
                                        "derivation was given; nothing usable would be kept (ADR-0029)")
                record({"id": f"{source['id']}.too_large", "file": filename, "url": source["downloadUrl"],
                        "sourceId": source["sourceId"], "licence": source["licence"], "bytes": size,
                        "sha256": sha256, "note": "over COMMIT_LIMIT_BYTES: not committed, only its derivation (ADR-0029)",
                        "retrievedAt": now().strftime("%Y-%m-%dT%H:%M:%SZ")}, None, filename)
                derived, found = derive(vector_path)
                name = f"{source['id']}-area-bands.csv"
                record(_entry(f"{source['id']}.area_bands", name, derived, source, now(), derived=True,
                              sourceBytes=size, sourceSha256=sha256, found=found), derived, name)
        logger.info("%s: fetched %d bytes", source["id"], size)
    return folder


__all__ = ["COMMIT_LIMIT_BYTES", "Deriver", "fetch_hazards", "load_sources", "probe_vector", "unverified"]

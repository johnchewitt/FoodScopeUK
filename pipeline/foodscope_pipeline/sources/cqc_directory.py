"""S44 CQC directory (England): keep the care homes of a provided edition (offline).

The Care Quality Commission publishes two different files on "Using CQC data":

- the **CQC directory** (CSV, weekly): every registered location, with its service types, postcode
  and local authority. It has **no coordinates, no bed numbers and no care-home flag**;
- the **care directory with filters** (monthly): adds registered beds and coordinates.

John provided the first one (23 December 2026 edition, received 30 December 2026). Its first lines
are a title and the production date; the column header follows. This module checks that structure and
writes the care-home rows only, with the columns the build reads. Phone numbers and the 42,000 rows
for GPs, dentists and other services (many named after a person) are not needed for any figure, so
they are not copied into the public repository. The original's size and SHA-256 are recorded, and the
row accounting is written beside the extract, so anyone holding the CQC file can repeat the step.

A care home is a location whose service types include "Residential homes" (care home without
nursing) or "Nursing homes" (care home with nursing).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

TITLE = "CQC Locations data"
PRODUCED = re.compile(r"^This data was produced on (\d{1,2} [A-Z][a-z]+ \d{4})$")
HEADER = (
    "Name", "Also known as", "Address", "Postcode", "Phone number", "Service's website (if available)",
    "Service types", "Date of latest check", "Specialisms/services", "Provider name", "Local authority",
    "Region", "Location URL", "CQC Location ID (for office use only)", "CQC Provider ID (for office use only)",
)
KEPT = ("CQC Location ID (for office use only)", "Name", "Postcode", "Service types", "Provider name",
        "CQC Provider ID (for office use only)", "Local authority", "Region")
RESIDENTIAL = "Residential homes"
NURSING = "Nursing homes"
EXTRACT_FILE = "cqc-directory-care-homes.csv"
ACCOUNT_FILE = "cqc-directory-account.json"
OGL = "Open Government Licence v3.0"
PAGE = "https://www.cqc.org.uk/about-us/transparency/using-cqc-data"


class CqcDirectoryError(RuntimeError):
    """The provided file is not a CQC directory with the verified structure."""


def service_types(value: str) -> set[str]:
    return {t.strip() for t in value.split("|") if t.strip()}


def is_care_home(types: set[str]) -> bool:
    return bool(types & {RESIDENTIAL, NURSING})


def read_directory(data: bytes) -> tuple[str, list[dict[str, str]]]:
    """The production date (YYYY-MM-DD) and every row; refuses an unexpected structure."""
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    if not rows or not rows[0] or rows[0][0].strip() != TITLE:
        raise CqcDirectoryError(f"first line is not '{TITLE}': {rows[0][:2] if rows else 'empty file'}")
    start = next((i for i, r in enumerate(rows[:12]) if tuple(c.strip() for c in r) == HEADER), None)
    if start is None:
        raise CqcDirectoryError("the verified column header was not found in the first 12 lines")
    produced = next((m[1] for r in rows[:start] if r and (m := PRODUCED.match(r[0].strip()))), None)
    if produced is None:
        raise CqcDirectoryError("the production date line is missing")
    out = []
    for n, r in enumerate(rows[start + 1:], start + 2):
        if not any(c.strip() for c in r):
            continue
        if len(r) != len(HEADER):
            raise CqcDirectoryError(f"line {n}: {len(r)} fields, expected {len(HEADER)}")
        out.append({k: v.strip() for k, v in zip(HEADER, r, strict=True)})
    ids = Counter(r["CQC Location ID (for office use only)"] for r in out)
    repeated = [k for k, v in ids.items() if v > 1]
    if repeated:
        raise CqcDirectoryError(f"location IDs repeat: {repeated[:5]}")
    return datetime.strptime(produced, "%d %B %Y").strftime("%Y-%m-%d"), out


def extract_directory(source: Path, raw_root: Path, received_at: str, original_name: str) -> Path:
    """Write `<raw_root>/cqc-provided/<edition>/` (extract, account, index.json); returns the folder."""
    data = source.read_bytes()
    edition, rows = read_directory(data)
    homes = sorted((r for r in rows if is_care_home(service_types(r["Service types"]))),
                   key=lambda r: r["CQC Location ID (for office use only)"])
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(KEPT)
    writer.writerows([r[k] for k in KEPT] for r in homes)
    extract = buf.getvalue().encode("utf-8")

    by_type: Counter[str] = Counter()
    for r in rows:
        by_type.update(service_types(r["Service types"]))
    account = {
        "edition": edition,
        "header": list(HEADER),
        "columnsKept": list(KEPT),
        "rows": len(rows),
        "careHomeRows": len(homes),
        "otherRows": len(rows) - len(homes),
        "locationsByServiceType": dict(sorted(by_type.items())),
        "note": "A location can have several service types, so the types add up to more than the rows.",
    }
    account_body = (json.dumps(account, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    folder = raw_root / "cqc-provided" / edition
    folder.mkdir(parents=True, exist_ok=True)

    def entry(item_id: str, name: str, body: bytes, description: str) -> dict:
        (folder / name).write_bytes(body)
        return {
            "id": item_id, "file": name, "sourceId": "S44", "description": description,
            "publisherUrl": PAGE, "licence": OGL,
            "attribution": ("Contains information from the Care Quality Commission, licensed under the "
                            "Open Government Licence v3.0."),
            "edition": edition, "derived": True,
            "providedBy": "John Hewitt (project owner), attached to the build session",
            "originalName": original_name, "receivedAt": received_at,
            "received": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
            "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
        }

    index = {"schemaVersion": 1, "files": [
        entry("cqc.directory_care_homes", EXTRACT_FILE, extract,
              f"CQC directory, {edition} edition: the {len(homes):,} care-home rows of {len(rows):,}, "
              "eight of the fifteen columns, values unchanged"),
        entry("cqc.directory_account", ACCOUNT_FILE, account_body,
              "Row accounting of the whole provided file: header, rows by service type, what was kept"),
    ]}
    (folder / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


__all__ = ["ACCOUNT_FILE", "CqcDirectoryError", "EXTRACT_FILE", "HEADER", "KEPT", "NURSING", "RESIDENTIAL",
           "extract_directory", "is_care_home", "read_directory", "service_types"]

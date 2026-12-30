"""S44 CQC registers (England): keep the care homes of a provided edition (offline).

The Care Quality Commission publishes two files on "Using CQC data", and John provided both:

- the **care directory with filters** (ODS, about monthly; 1 December 2026 edition): coordinates,
  registered beds, dormancy and CQC's own list of dual registrations. The published figures use it;
- the **CQC directory** (CSV, about weekly; 23 December 2026 edition): every registered location with
  its service types, postcode and local authority, but **no coordinates, beds or care-home flag**. It
  is the fallback when CQC's monthly file is late, as CQC says it can be.

Both hold data no figure needs: phone numbers, registered managers' and nominated individuals' names,
and 42,000 rows for GPs, dentists and other services, many named after a person. Only the care-home
rows and the columns the build reads are written to the public repository. The original's size and
SHA-256 are recorded, with the row accounting, so anyone holding the CQC file can repeat the step.

A care home is a location with the service type "care home service without nursing" ("Residential
homes" in the CSV) or "with nursing" ("Nursing homes"). One with both is a nursing home (CQC's README).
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

from foodscope_pipeline.sources.ods import Cell, iter_sheets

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
# Care directory with filters: verified 30 Dec 2026 in the 1 December 2026 edition.
FILTERS_SHEET = "HSCA_Active_Locations"
DUAL_SHEET = "Dual_Registration_Locations"
README_SHEET = "README"
AS_AT = re.compile(r"CQC database as at (\d{1,2} [A-Z][a-z]+ \d{4})")
F_ID, F_NAME, F_DORMANT, F_CARE_HOME, F_BEDS = (
    "Location ID", "Location Name", "Dormant (Y/N)", "Care home?", "Care homes beds")
F_POSTCODE, F_AUTHORITY, F_UPRN, F_LAT, F_LON, F_PROVIDER = (
    "Location Postal Code", "Location Local Authority", "Location UPRN ID", "Location Latitude",
    "Location Longitude", "Provider ID")
F_NURSING = "Service type - Care home service with nursing"
F_RESIDENTIAL = "Service type - Care home service without nursing"
F_PRIMARY = "Primary ID (Dual registration locations)"
FILTERS_KEPT = (F_ID, F_NAME, F_DORMANT, F_CARE_HOME, F_BEDS, F_POSTCODE, F_AUTHORITY, F_UPRN, F_LAT, F_LON,
                F_PROVIDER, F_NURSING, F_RESIDENTIAL, F_PRIMARY)
D_LINKED = "Linked Organisation ID"
DUAL_KEPT = (F_ID, D_LINKED, "Relationship", "Relationship Start Date", "Primary ID")
FILTERS_FILE = "care-directory-care-homes.csv"
DUAL_FILE = "care-directory-dual-registrations.csv"
FILTERS_ACCOUNT_FILE = "care-directory-account.json"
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


def _csv(header: tuple[str, ...], rows: list[list[str]]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _json(doc: object) -> bytes:
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _write(raw_root: Path, edition: str, source: Path, received_at: str, original_name: str,
           files: list[tuple[str, str, bytes, str]]) -> Path:
    """Write the files (id, name, body, description) and index.json to cqc-provided/<edition>/."""
    folder = raw_root / "cqc-provided" / edition
    folder.mkdir(parents=True, exist_ok=True)
    received = {"bytes": source.stat().st_size, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    entries = []
    for item_id, name, body, description in files:
        (folder / name).write_bytes(body)
        entries.append({
            "id": item_id, "file": name, "sourceId": "S44", "description": description,
            "publisherUrl": PAGE, "licence": OGL,
            "attribution": ("Contains information from the Care Quality Commission, licensed under the "
                            "Open Government Licence v3.0."),
            "edition": edition, "derived": True,
            "providedBy": "John Hewitt (project owner), attached to the build session",
            "originalName": original_name, "receivedAt": received_at, "received": received,
            "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
        })
    (folder / "index.json").write_bytes(_json({"schemaVersion": 1, "files": entries}))
    return folder


def extract_directory(source: Path, raw_root: Path, received_at: str, original_name: str) -> Path:
    """The CQC directory (CSV): care-home rows and row accounting; returns the folder."""
    edition, rows = read_directory(source.read_bytes())
    homes = sorted((r for r in rows if is_care_home(service_types(r["Service types"]))),
                   key=lambda r: r["CQC Location ID (for office use only)"])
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
    return _write(raw_root, edition, source, received_at, original_name, [
        ("cqc.directory_care_homes", EXTRACT_FILE, _csv(KEPT, [[r[k] for k in KEPT] for r in homes]),
         f"CQC directory, {edition} edition: the {len(homes):,} care-home rows of {len(rows):,}, "
         "eight of the fifteen columns, values unchanged"),
        ("cqc.directory_account", ACCOUNT_FILE, _json(account),
         "Row accounting of the whole provided file: header, rows by service type, what was kept"),
    ])


def _text(value: Cell) -> str:
    """A cell as CSV text; whole numbers without a decimal point."""
    if value is None:
        return ""
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return value.strip()


def extract_filters(source: Path, raw_root: Path, received_at: str, original_name: str) -> Path:
    """The care directory with filters (ODS): care homes, dual registrations and accounting."""
    as_at: str | None = None
    headers: dict[str, list[str]] = {}
    homes: list[list[str]] = []
    dual: list[list[str]] = []
    counts: Counter[str] = Counter()
    ids: set[str] = set()
    for sheet, cells in iter_sheets(source, {README_SHEET, FILTERS_SHEET, DUAL_SHEET}):
        row = [_text(c) for c in cells]
        if sheet == README_SHEET:
            as_at = as_at or next((m[1] for c in row if (m := AS_AT.search(c))), None)
            continue
        if sheet not in headers:
            headers[sheet] = row
            wanted = FILTERS_KEPT if sheet == FILTERS_SHEET else DUAL_KEPT
            if missing := [k for k in wanted if k not in row]:
                raise CqcDirectoryError(f"{source.name}: sheet {sheet} lacks the verified columns {missing}")
            continue
        header = headers[sheet]
        record = dict(zip(header, row + [""] * (len(header) - len(row)), strict=True))
        if sheet == DUAL_SHEET:
            dual.append([record[k] for k in DUAL_KEPT])
            continue
        counts["rows"] += 1
        if record[F_ID] in ids:
            raise CqcDirectoryError(f"{source.name}: location ID {record[F_ID]} repeats")
        ids.add(record[F_ID])
        flag, typed = record[F_CARE_HOME] == "Y", "Y" in (record[F_NURSING], record[F_RESIDENTIAL])
        if flag != typed:
            raise CqcDirectoryError(f"{source.name}: {record[F_ID]}: care-home flag and service type disagree")
        if flag:
            homes.append([record[k] for k in FILTERS_KEPT])
    if as_at is None:
        raise CqcDirectoryError(f"{source.name}: the README does not say 'CQC database as at <date>'")
    if not homes or not dual:
        raise CqcDirectoryError(f"{source.name}: no care homes or no dual registrations")
    homes.sort()
    dual.sort()
    edition = datetime.strptime(as_at, "%d %B %Y").strftime("%Y-%m-%d")
    account = {
        "edition": edition,
        "headers": headers,
        "columnsKept": {FILTERS_SHEET: list(FILTERS_KEPT), DUAL_SHEET: list(DUAL_KEPT)},
        "rows": counts["rows"],
        "careHomeRows": len(homes),
        "otherRows": counts["rows"] - len(homes),
        "dualRegistrationRows": len(dual),
    }
    return _write(raw_root, edition, source, received_at, original_name, [
        ("cqc.care_directory", FILTERS_FILE, _csv(FILTERS_KEPT, homes),
         f"CQC care directory with filters, {edition} edition: the {len(homes):,} care-home rows of "
         f"{counts['rows']:,}, {len(FILTERS_KEPT)} of the {len(headers[FILTERS_SHEET])} columns, values unchanged"),
        ("cqc.dual_registrations", DUAL_FILE, _csv(DUAL_KEPT, dual),
         "CQC's list of locations registered by two providers, with the linked location of each"),
        ("cqc.care_directory_account", FILTERS_ACCOUNT_FILE, _json(account),
         "Row accounting of the whole provided file: headers, rows, what was kept"),
    ])


__all__ = ["ACCOUNT_FILE", "CqcDirectoryError", "DUAL_FILE", "EXTRACT_FILE", "FILTERS_FILE", "FILTERS_KEPT",
           "HEADER", "KEPT", "NURSING", "RESIDENTIAL", "extract_directory", "extract_filters", "is_care_home",
           "read_directory", "service_types"]

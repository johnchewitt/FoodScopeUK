"""The CQC directory reader (S44) on synthetic rows, and the committed December 2026 extract."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path

import pytest

from foodscope_pipeline.establishments import Home, merge_dual_registrations, read_directory_homes
from foodscope_pipeline.sources.cqc_directory import (
    HEADER,
    CqcDirectoryError,
    extract_directory,
    read_directory,
)
from foodscope_pipeline.sources.ons_mye import read_counties

ROOT = Path(__file__).resolve().parents[2]
EDITION = ROOT / "pipeline" / "raw" / "cqc-provided" / "2026-12-23"
MYE = ROOT / "pipeline" / "raw" / "ons" / "2026-10-24" / "mye25tablesuk.xlsx"
PUBLISHED = ROOT / "public" / "data" / "snapshots" / "2026-12-30" / "establishments" / "care-homes.json"


def directory(rows: list[dict[str, str]], produced: str = "23 December 2026") -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    blank = [""] * 14
    w.writerows([["CQC Locations data", *blank], ["", *blank],
                 [f"This data was produced on {produced}", *blank], ["", *blank], HEADER])
    w.writerows([r.get(h, "") for h in HEADER] for r in rows)
    return buf.getvalue().encode("utf-8")


def location(n: int, types: str) -> dict[str, str]:
    return {"Name": f"Home {n}", "Postcode": "ZZ1 1ZZ", "Service types": types, "Phone number": "0000",
            "Provider name": f"Provider {n}", "Local authority": "Alpha",
            "CQC Location ID (for office use only)": f"1-{n}"}


def test_extract_keeps_care_homes_only_and_accounts_for_every_row(tmp_path: Path) -> None:
    source = tmp_path / "in.csv"
    source.write_bytes(directory([location(1, "Nursing homes"), location(2, "Dentist"),
                                  location(3, "Homecare agencies|Residential homes")]))
    folder = extract_directory(source, tmp_path / "raw", "2026-12-30T00:00:00Z", "in.csv")
    assert folder.name == "2026-12-23"
    text = (folder / "cqc-directory-care-homes.csv").read_text()
    assert "Home 1" in text and "Home 3" in text and "Home 2" not in text
    assert "0000" not in text  # phone numbers are not copied
    account = json.loads((folder / "cqc-directory-account.json").read_text())
    assert (account["rows"], account["careHomeRows"], account["otherRows"]) == (3, 2, 1)


@pytest.mark.parametrize(("data", "message"), [
    (b"Name,Postcode\nA,B\n", "first line"),
    (directory([]).replace(b"Local authority", b"Council"), "column header"),
    (directory([]).replace(b"produced on", b"made on"), "production date"),
    (directory([location(1, "Dentist"), location(1, "Dentist")]), "repeat"),
])
def test_an_unexpected_file_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(CqcDirectoryError, match=message):
        read_directory(data)


def test_dual_registrations_merge_but_two_homes_of_one_provider_do_not() -> None:
    def home(name: str, provider: str, **kw: object) -> Home:
        return Home(name=name, postcode="ZZ1 1ZZ", provider=provider, nursing=bool(kw.pop("nursing", False)), **kw)

    homes, merged = merge_dual_registrations([
        home("The Elms", "A", beds=20), home("The  Elms.", "B", nursing=True, authority="Alpha"),
        home("The Oaks", "C"), home("The Oaks", "C"),
        home("The Ash", "D", authority="Alpha"), home("The Ash", "E", authority="Beta"),
    ])
    assert merged == 1
    assert len(homes) == 5
    elms = next(h for h in homes if "Elms" in h.name)
    assert (elms.registrations, elms.beds, elms.nursing, elms.authority) == (2, 20, True, "Alpha")


def test_counties_cover_every_non_metropolitan_district() -> None:
    counties = {c.name: c for c in read_counties(MYE)}
    assert len(counties) == 21
    assert sum(len(c.districts) for c in counties.values()) == 164
    assert "E07000145" in counties["Norfolk"].districts  # Great Yarmouth
    assert counties["Norfolk"].population == 945_427


def test_published_figures_equal_a_plain_count_of_the_register() -> None:
    """Registrations per authority, counted from the extract without the build's code."""
    doc = json.loads(PUBLISHED.read_text())
    with (EDITION / "cqc-directory-care-homes.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    plain = Counter(r["Local authority"] for r in rows)
    published = {a["name"]: a for a in doc["authorities"]}
    merged_from_blank = {"Essex": 1}  # Bailey Lodge's second registration names no authority
    for name, a in published.items():
        assert a["registrations"] == plain[name] + merged_from_blank.get(name, 0), name
    t = doc["totals"]
    assert t["registrations"] == len(rows) == 14_925
    assert t["careHomes"] == t["registrations"] - t["dualRegistrations"] == 14_430
    assert t["assigned"] == sum(a["careHomes"] for a in doc["authorities"]) == t["careHomes"] - t["unassigned"]
    assert t["beds"] is None  # not in this file: never zero
    assert len(read_directory_homes(EDITION / "cqc-directory-care-homes.csv")["homes"]) == 14_925


def test_every_english_council_is_covered_exactly_once() -> None:
    doc = json.loads(PUBLISHED.read_text())
    lad = json.loads((ROOT / "public/data/snapshots/2026-10-24/local/lad-indicators.json").read_text())
    english = {c["code"]: c["population"] for c in lad["councils"] if c["nation"] == "England"}
    covered = [c for a in doc["authorities"] for c in a["councils"]]
    assert sorted(covered) == sorted(english)
    for a in doc["authorities"]:
        assert a["population"] == sum(english[c] for c in a["councils"]), a["name"]

"""The CQC readers (S44) on synthetic rows, and the two committed December 2026 extracts."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from foodscope_pipeline.establishments import (
    EstablishmentsInputs,
    Home,
    build_establishments,
    merge_registrations,
    read_directory_homes,
)
from foodscope_pipeline.sources.cqc_directory import (
    HEADER,
    CqcDirectoryError,
    DUAL_KEPT,
    FILTERS_KEPT,
    extract_directory,
    extract_filters,
    read_directory,
)
from foodscope_pipeline.sources.ons_mye import read_counties

ROOT = Path(__file__).resolve().parents[2]
EDITION = ROOT / "pipeline" / "raw" / "cqc-provided" / "2026-12-23"  # CQC directory (fallback)
FILTERS = ROOT / "pipeline" / "raw" / "cqc-provided" / "2026-12-01"  # care directory with filters (published)
SCHEMAS = ROOT / "schemas"
FIXTURE = ROOT / "tests" / "fixtures" / "care-homes-cqc-directory-2026-12-23.json"
LAD = ROOT / "public/data/snapshots/2026-10-24/local/lad-indicators.json"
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


def home(n: int, name: str, provider: str, **kw: object) -> Home:
    return Home(id=f"1-{n}", name=name, postcode="ZZ1 1ZZ", provider=provider,
                nursing=bool(kw.pop("nursing", False)), **kw)


def test_two_registrations_merge_but_two_homes_of_one_provider_do_not() -> None:
    homes, listed, repeated = merge_registrations([
        home(1, "The Elms", "A", beds=20), home(2, "The  Elms.", "B", nursing=True, authority="Alpha"),
        home(3, "The Oaks", "C"), home(4, "The Oaks", "C"),
        home(5, "The Ash", "D", authority="Alpha"), home(6, "The Ash", "E", authority="Beta"),
    ])
    assert (listed, repeated) == (0, 1)
    assert len(homes) == 5
    elms = next(h for h in homes if "Elms" in h.name)
    assert (elms.registrations, elms.beds, elms.nursing, elms.authority) == (2, 20, True, "Alpha")


def test_cqcs_list_merges_homes_whose_names_differ_and_its_primary_record_leads() -> None:
    homes, listed, repeated = merge_registrations(
        [home(1, "Clarendon Court", "A", beds=42, dormant=True),
         home(2, "Clarendon Court Care Home", "B", beds=25, primary=True, dormant=False)],
        [("1-1", "1-2"), ("1-2", "1-1"), ("1-2", "1-99")])  # both directions; one link is not a care home
    assert (len(homes), listed, repeated) == (1, 1, 0)
    assert (homes[0].id, homes[0].beds, homes[0].dormant) == ("1-2", 25, False)


ODS_NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
          'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
          'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"')


def care_ods(path: Path, homes: list[dict[str, str]], as_at: str = "CQC database as at 01 December 2026",
             drop: str = "") -> Path:
    """A care directory with filters: README, homes and one dual registration; `drop` leaves a column out."""
    def row(cells: list[str]) -> str:
        return "<table:table-row>" + "".join(
            f'<table:table-cell office:value-type="string"><text:p>{c}</text:p></table:table-cell>' if c
            else "<table:table-cell/>" for c in cells) + "</table:table-row>"

    header = [c for c in ("Registered manager", *FILTERS_KEPT) if c != drop]
    sheets = {
        "README": row([f"Source: {as_at}"]),
        "HSCA_Active_Locations": row(header) + "".join(row([h.get(c, "") for c in header]) for h in homes),
        "Dual_Registration_Locations": row(list(DUAL_KEPT)) + row(
            ["1-1", "1-2", "Dual Registration", "2026-01-01", "Y"]),
    }
    body = "".join(f'<table:table table:name="{n}">{r}</table:table>' for n, r in sheets.items())
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("content.xml", f"<office:document-content {ODS_NS}><office:body><office:spreadsheet>{body}"
                                  "</office:spreadsheet></office:body></office:document-content>")
    return path


def care_row(n: int, flag: str = "Y") -> dict[str, str]:
    return {"Location ID": f"1-{n}", "Location Name": f"Home {n}", "Care home?": flag, "Care homes beds": "9",
            "Registered manager": "Someone, A", "Service type - Care home service with nursing": flag * (flag == "Y")}


def test_filters_extract_keeps_care_homes_and_leaves_names_of_people_out(tmp_path: Path) -> None:
    source = care_ods(tmp_path / "in.ods", [care_row(1), care_row(2, "N")])
    folder = extract_filters(source, tmp_path / "raw", "2026-12-30T00:00:00Z", "in.ods")
    assert folder.name == "2026-12-01"
    text = "".join(p.read_text() for p in folder.iterdir() if p.suffix == ".csv")
    assert "Home 1" in text and "Home 2" not in text and "Someone" not in text
    account = json.loads((folder / "care-directory-account.json").read_text())
    assert (account["rows"], account["careHomeRows"], account["dualRegistrationRows"]) == (2, 1, 1)


@pytest.mark.parametrize(("kw", "message"), [
    ({"as_at": "undated"}, "as at"),
    ({"drop": "Care homes beds"}, "lacks the verified columns"),
    ({"homes": [care_row(1), care_row(1)]}, "repeats"),
    ({"homes": [{**care_row(1), "Service type - Care home service with nursing": ""}]}, "disagree"),
])
def test_an_unexpected_filters_file_is_refused(tmp_path: Path, kw: dict, message: str) -> None:
    source = care_ods(tmp_path / "in.ods", kw.pop("homes", [care_row(1)]), **kw)
    with pytest.raises(CqcDirectoryError, match=message):
        extract_filters(source, tmp_path / "raw", "2026-12-30T00:00:00Z", "in.ods")


def test_committed_extracts_name_no_manager_or_phone() -> None:
    for folder in (EDITION, FILTERS):
        for path in folder.glob("*.csv"):
            header = path.read_text(encoding="utf-8").splitlines()[0].lower()
            assert not any(w in header for w in ("manager", "telephone", "phone", "nominated", "partner")), path


def test_counties_cover_every_non_metropolitan_district() -> None:
    counties = {c.name: c for c in read_counties(MYE)}
    assert len(counties) == 21
    assert sum(len(c.districts) for c in counties.values()) == 164
    assert "E07000145" in counties["Norfolk"].districts  # Great Yarmouth
    assert counties["Norfolk"].population == 945_427


def test_published_totals_reconcile_with_the_register() -> None:
    doc = json.loads(PUBLISHED.read_text())
    with (FILTERS / "care-directory-care-homes.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    t = doc["totals"]
    assert doc["basis"] == "coordinates"
    assert t["registrations"] == len(rows) == 14_914
    assert (t["dualRegistrations"], t["repeatedRegistrations"]) == (466, 22)
    assert t["careHomes"] == t["registrations"] - t["dualRegistrations"] - t["repeatedRegistrations"] == 14_426
    assert t["assigned"] == sum(a["careHomes"] for a in doc["authorities"]) == t["careHomes"] - t["unassigned"]
    assert t["beds"] == sum(a["beds"] for a in doc["authorities"]) == 457_111
    # Every registration is in the authority CQC itself names: councils summed to that level.
    lad = json.loads(LAD.read_text())
    name = {c["code"]: c["name"] for c in lad["councils"]}
    name |= {d: c.name for c in read_counties(MYE) for d in c.districts}
    placed: Counter[str] = Counter()
    for a in doc["authorities"]:
        placed[name[a["code"]]] += a["registrations"]
    plain = Counter(r["Location Local Authority"] for r in rows if r["Location Latitude"])
    assert {k: v for k, v in placed.items() if v} == dict(plain)
    qa = json.loads((ROOT / "pipeline" / "reports" / "establishments-qa-2026-12-30.json").read_text())
    assert qa["outsideNamedAuthority"] == []


def test_the_weekly_directory_still_builds_by_council_or_county(tmp_path: Path) -> None:
    """The fallback route, and the fixture the app's county tests use."""
    inputs = EstablishmentsInputs(provided_dir=EDITION, bfe_dir=tmp_path, lad_indicators=LAD, mye_workbook=MYE)
    out, *_ = build_establishments("2026-12-30", inputs, tmp_path / "out", tmp_path / "reports", SCHEMAS)
    doc = json.loads(out.read_text())
    assert doc == json.loads(FIXTURE.read_text())
    with (EDITION / "cqc-directory-care-homes.csv").open(encoding="utf-8", newline="") as f:
        plain = Counter(r["Local authority"] for r in csv.DictReader(f))
    merged_from_blank = {"Essex": 1}  # Bailey Lodge's second registration names no authority
    for a in doc["authorities"]:
        assert a["registrations"] == plain[a["name"]] + merged_from_blank.get(a["name"], 0), a["name"]
    assert (doc["totals"]["registrations"], doc["totals"]["careHomes"]) == (14_925, 14_430)
    assert doc["totals"]["beds"] is None  # not in this file: never zero
    assert len(read_directory_homes(EDITION / "cqc-directory-care-homes.csv")["homes"]) == 14_925


def test_every_english_council_is_covered_exactly_once() -> None:
    doc = json.loads(PUBLISHED.read_text())
    lad = json.loads((ROOT / "public/data/snapshots/2026-10-24/local/lad-indicators.json").read_text())
    english = {c["code"]: c["population"] for c in lad["councils"] if c["nation"] == "England"}
    covered = [c for a in doc["authorities"] for c in a["councils"]]
    assert sorted(covered) == sorted(english)
    for a in doc["authorities"]:
        assert a["population"] == sum(english[c] for c in a["councils"]), a["name"]

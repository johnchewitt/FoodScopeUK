"""Read the Environment Agency's own counts at risk of flooding by council (S46; offline).

"Risk of Flooding from Rivers and Sea - Key Summary Information" is a ZIP of two workbooks. The
people workbook is the residential property count multiplied by an average household size that its
first sheet states; the properties workbook gives the same homes by type. Both are read, and
every council's people must equal its homes times that household size, or the read stops.

Councils are given by name only. Names are matched to the published council list exactly, apart from
`OTHER_NAMES`. Anything unexpected stops the read: a sheet, title, band or council that is not there.
"""

from __future__ import annotations

import re
import zipfile
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

BANDS = ("high", "medium", "low", "veryLow")
BAND_HEADS = ("Total High", "Total Medium", "Total Low", "Total Very Low", "Total at Risk")
SHEET = "LA"
# The workbook uses the name this council voted for in September 2024 and later decided not to take
# (tewkesbury.gov.uk/new-name, read on 2 January 2027). ONS, and this site, call it Tewkesbury.
OTHER_NAMES = {"North Gloucestershire": "Tewkesbury"}


class FloodCountsError(RuntimeError):
    """The Agency's workbooks are not what was verified on 2 January 2027."""


def _rows(archive: zipfile.ZipFile, kind: str) -> tuple[list[tuple], str, str]:
    """The council sheet, the first sheet's text and the edition (YYYY-MM) of one workbook."""
    hits = [(n, m) for n in archive.namelist() if (m := re.search(rf"RoFRS_{kind}AtRisk_v(\d{{4}})(\d{{2}})\.xlsx$", n))]
    if len(hits) != 1:
        raise FloodCountsError(f"expected one {kind} workbook, found {[n for n, _ in hits]}")
    name, m = hits[0]
    book = load_workbook(BytesIO(archive.read(name)), read_only=True, data_only=True)
    if SHEET not in book.sheetnames:
        raise FloodCountsError(f"{name}: no sheet {SHEET}")
    about = "\n".join(str(r[0]) for r in book.worksheets[0].iter_rows(values_only=True) if r and r[0])
    return [tuple(r) for r in book[SHEET].iter_rows(values_only=True)], about, f"{m[1]}-{m[2]}"


def _table(rows: list[tuple], title: str, heads: tuple[str, ...], first: int) -> dict[str, tuple[float, ...]]:
    """Name → values of the table under `title`, whose column heads are `heads`; rows end at TOTAL (kept)."""
    at = [i for i, r in enumerate(rows) if r and r[0] == title]
    if len(at) != 1:
        raise FloodCountsError(f"table not found once: {title}")
    head = next((i for i in range(at[0] + 1, min(at[0] + 6, len(rows))) if rows[i][1] == heads[0]), None)
    if head is None or tuple(rows[head][1:1 + len(heads)]) != heads:
        raise FloodCountsError(f"{title}: unexpected column heads")
    out: dict[str, tuple[float, ...]] = {}
    for r in rows[head + 1:]:
        if not isinstance(r[0], str) or not all(isinstance(v, int | float) for v in r[1:1 + first]):
            break
        name = r[0].strip()
        if name in out:
            raise FloodCountsError(f"{title}: {name} appears twice")
        out[name] = tuple(float(v) for v in r[1:1 + first])
        if name == "TOTAL":
            return out
    raise FloodCountsError(f"{title}: no TOTAL row")


def read_flood_counts(path: Path, codes_by_name: dict[str, str]) -> dict:
    """Homes, people and share of people per English council and for England, by likelihood band."""
    with zipfile.ZipFile(path) as z:
        people_rows, about, edition = _rows(z, "People")
        property_rows, _, other = _rows(z, "Properties")
    if edition != other:
        raise FloodCountsError(f"the workbooks are of different editions: {edition} and {other}")
    size = re.search(r"average household size of (\d+\.\d+)", about)
    if not size:
        raise FloodCountsError("the people workbook no longer states its household size")
    household = float(size[1])

    people = _table(people_rows, "PEOPLE AT RISK BY LOCAL AUTHORITY", BAND_HEADS, 5)
    share = _table(people_rows, "PERCENTAGE OF PEOPLE AT RISK BY LOCAL AUTHORITY",
                   tuple(f"{h} %" for h in BAND_HEADS), 5)
    types = ("Residential", "Non-residential", "Unclassified") * 4
    homes = _table(property_rows, "PROPERTIES AT RISK BY LOCAL AUTHORITY - BREAKDOWN BY PROPERTY TYPE", types, 12)
    # The properties workbook leaves out councils with nobody at risk (Camden and Islington, December 2026).
    homes |= {name: (0.0,) * 12 for name in people if name not in homes and not any(people[name])}
    if not set(people) == set(share) == set(homes):
        raise FloodCountsError("the tables do not list the same councils")

    def record(name: str) -> dict:
        residential = homes[name][::3]
        for h, p in zip(residential, people[name], strict=False):
            if h != int(h) or abs(h * household - p) > 0.01:
                raise FloodCountsError(f"{name}: {p} people is not {h} homes × {household}")
        if abs(sum(people[name][:4]) - people[name][4]) > 0.05 or abs(sum(share[name][:4]) - share[name][4]) > 0.005:
            raise FloodCountsError(f"{name}: the bands do not add up to the total at risk")
        return {"homes": dict(zip(BANDS, map(int, residential), strict=True)),
                "people": dict(zip(BANDS, people[name][:4], strict=True)),
                "sharePercent": dict(zip(BANDS, share[name][:4], strict=True))}

    england = record("TOTAL")
    councils: dict[str, dict] = {}
    for name in people:
        if name == "TOTAL":
            continue
        code = codes_by_name.get(OTHER_NAMES.get(name, name))
        if code is None:
            raise FloodCountsError(f"council not recognised: {name}")
        councils[code] = record(name)
    missing = {c for c in codes_by_name.values() if c.startswith("E")} - set(councils)
    if missing:
        raise FloodCountsError(f"councils missing from the workbook: {sorted(missing)[:5]}")
    for band in BANDS:
        if sum(c["homes"][band] for c in councils.values()) != england["homes"][band]:
            raise FloodCountsError(f"council homes do not add up to England's ({band})")
    return {"edition": edition, "householdSize": household, "england": england, "councils": councils}


__all__ = ["BANDS", "FloodCountsError", "OTHER_NAMES", "read_flood_counts"]

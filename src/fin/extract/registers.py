"""Read a billing-system registers workbook (sales sheets, purchase sheets or both) with a profile.

A `registers` profile (`fin.extract.profiles`) gives the headers of a sales sheet, of a purchase
sheet or of both. `read_registers` finds every sheet that has a kind's headers (one sheet per year
is usual; the column header may be on any of the first rows; of the confirmed and shipped profiles
that fit, the one that finds the most of its fields, a confirmed one first on a tie) and returns
their non-blank rows with sheet and row number, as `fin.extract.ledger` does for Tally exports.
What the rows mean is `fin.diligence.registers`'s.

E807 when no profile fits, with the title and header lines of every sheet listed (never data rows,
which hold names) and the command for Claude to propose a profile; also when one sheet fits both
kinds, or no sheet found has a row. The unit is read as for a Tally export
(`fin.extract.ledger.resolve_unit`, over the lines above each sheet's column header).
"""

import re
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.extract.headers import Header, find_header, header_texts
from fin.extract.ledger import (
    NOTHING_GIVEN,
    Given,
    SheetRow,
    _left,
    _lines,
    _rows,
    columns_said,
    resolve_unit,
)
from fin.extract.profile_fields import REGISTER_REQUIRED
from fin.extract.profile_store import Choice, candidates
from fin.extract.profiles import Profile, no_profile, replace_profile
from fin.extract.shown import shown
from fin.extract.workbook import open_workbook

Sheets = list[tuple[Worksheet, tuple[int, dict[int, str]]]]
Found = dict[str, Sheets]


SIDE_WORDS = {
    "sales": re.compile(r"sale|customer|client", re.IGNORECASE),
    "purchase": re.compile(r"purchase|vendor|supplier", re.IGNORECASE),
}


@dataclass(frozen=True)
class RegisterTable:
    """`profile` carries the unit used; `headers`: each sheet kind's column header (text, field)
    on its first sheet; `said`: the columns and sheets left out."""

    profile: Profile
    rows: dict[str, list[SheetRow]]
    headers: tuple[Header, ...] = ()
    unit_from: str = ""
    said: tuple[str, ...] = ()


def read_registers(
    path: Path,
    profile: Choice = None,
    *,
    root: Path | None = None,
    given: Given = NOTHING_GIVEN,
    company: str | None = None,
) -> RegisterTable:
    """The rows of `path` read with the `registers` profile chosen (a name or a draft), or the one
    of the confirmed and shipped ones that fits best (`root`: the data folder)."""
    tried = candidates(root, "registers", profile)
    book = open_workbook(path, data_only=True)
    problems: list[str] = []
    hit = best_fit(book, tried, problems)
    if hit is not None:
        return _table(path, book, hit, (given, company))
    extra = f" Problems: {'; '.join(problems)}." if problems else ""
    raise no_profile(path, "registers", tried, f"{shown(book)}.{extra}", company)


def best_fit(
    book: Workbook, tried: list[Profile], problems: list[str] | None = None
) -> tuple[Profile, Found] | None:
    """The profile that fits `book` best (the first on a tie) and each sheet kind's sheets and
    headers; None when none fits (the reasons in `problems`)."""
    notes = problems if problems is not None else []
    fitting = [(p, found) for p in tried if (found := _fitting(book, p, notes))]
    if not fitting:
        return None
    return max(fitting, key=lambda hit: _fit(hit[0], hit[1]))


def _part(profile: Profile, part: str) -> Profile:
    return replace_profile(
        profile, columns=profile.parts[part], required=frozenset(REGISTER_REQUIRED[part])
    )


def _fit(profile: Profile, found: Found) -> tuple[int, int]:
    """(fields found over the sheet kinds, minus the mapped fields not found)."""
    got = sum(len({f for _, (_, cols) in hits for f in cols.values()}) for hits in found.values())
    mapped = sum(len(set(c.values())) for c in profile.parts.values())
    return got, got - mapped


def side_named(text: str) -> str | None:
    """'sales' or 'purchase', when a sheet's (or file's) name says one of them."""
    sides = {part for part, words in SIDE_WORDS.items() if words.search(text)}
    return sides.pop() if len(sides) == 1 else None


def _fitting(book: Workbook, profile: Profile, problems: list[str]) -> Found:
    """Each sheet kind's sheets and headers that have rows under them; a sheet that fits both kinds
    is the one its name says. Empty when there are none, or a sheet that fits both names neither,
    with the reason in `problems`."""
    found: Found = {}
    for part in profile.parts:
        sub = _part(profile, part)
        hits: Sheets = [(s, h) for s in book.worksheets if (h := find_header(s, sub)) is not None]
        filled: Sheets = [(s, h) for s, h in hits if any(True for _ in _rows(s, *h, sub))]
        if filled:
            found[part] = filled
        elif hits:
            problems.append(f"{profile.name}: no rows below the {part} column header")
    both = {s.title for s, _ in found.get("sales", [])} & {
        s.title for s, _ in found.get("purchase", [])
    }
    said = {title: part for title in both if (part := side_named(title))}
    if said and both == said.keys():
        kept = {
            part: [(s, h) for s, h in hits if said.get(s.title, part) == part]
            for part, hits in found.items()
        }
        return {part: hits for part, hits in kept.items() if hits}
    if both:
        problems.append(
            f"{profile.name}: sheet {', '.join(sorted(both))} has both the sales and purchase "
            "headers; give the profile only the one it is"
        )
        return {}
    return found


def _table(
    path: Path,
    book: Workbook,
    hit: tuple[Profile, Found],
    unit: tuple[Given, str | None],
) -> RegisterTable:
    (profile, found), (given, company) = hit, unit
    sheets = [(part, s, h) for part, hits in found.items() for s, h in hits]
    rows: dict[str, list[SheetRow]] = {part: [] for part in found}
    lines: list[str] = []
    for part, sheet, header in sheets:
        rows[part] += _rows(sheet, *header, _part(profile, part))
        lines += _lines(sheet, header[0], profile)
    rupees, unit_from = resolve_unit(lines, profile, given.unit, path, company)
    headers = tuple(
        h
        for part, hits in found.items()
        for h in header_texts(hits[0][0], hits[0][1][0], _part(profile, part))
    )
    said = columns_said(profile, headers) + _left(book, {s.title for _, s, _ in sheets})
    return RegisterTable(
        replace_profile(profile, unit=rupees), rows, headers, unit_from, tuple(said)
    )

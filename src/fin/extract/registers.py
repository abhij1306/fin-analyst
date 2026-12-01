"""Read a billing-system registers workbook (a sales sheet and a purchase sheet) with a profile.

A `registers` profile (`fin.extract.profiles`) gives the headers of each sheet kind.
`read_registers` finds, for each kind, the one sheet that has all of that kind's headers (the column
header may be on any of the first rows; of the confirmed and shipped profiles that fit, the one that
finds the most of its fields, a confirmed one first on a tie) and returns its non-blank rows with
sheet and row number, as `fin.extract.ledger` does for Tally exports. What the rows mean is
`fin.diligence.registers`'s.

E807 when no profile fits, with the title and header lines of every sheet listed (never data rows,
which hold names) and the command for Claude to propose a profile; also when a kind is found on
more than one sheet, or one sheet fits both kinds. The unit is read as for a Tally export
(`fin.extract.ledger.resolve_unit`, over the lines above each sheet's column header).
"""

from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook

from fin.extract.excel import open_workbook
from fin.extract.ledger import (
    Header,
    SheetRow,
    _header,
    _lines,
    _rows,
    _top_rows,
    header_texts,
    resolve_unit,
)
from fin.extract.profile_store import Choice, candidates
from fin.extract.profiles import REGISTER_REQUIRED, Profile, no_profile, replace_profile
from fin.ingest_read import GivenUnit


@dataclass(frozen=True)
class RegisterTable:
    """`profile` carries the unit used; `headers`: each sheet kind's column header (text, field)."""

    profile: Profile
    rows: dict[str, list[SheetRow]]
    headers: tuple[Header, ...] = ()
    unit_from: str = ""


def read_registers(
    path: Path,
    profile: Choice = None,
    *,
    root: Path | None = None,
    given: GivenUnit | None = None,
    company: str | None = None,
) -> RegisterTable:
    """The rows of `path` read with the `registers` profile chosen (a name or a draft), or the one
    of the confirmed and shipped ones that fits best (`root`: the data folder)."""
    tried = candidates(root, "registers", profile)
    book = open_workbook(path, data_only=True)
    problems: list[str] = []
    hit = best_fit(book, tried, problems)
    if hit is not None:
        return _table(path, hit[0], hit[1], (given, company))
    shown = "; ".join(f"sheet {s.title!r}: " + " / ".join(_top_rows(s)) for s in book.worksheets)
    extra = f" Problems: {'; '.join(problems)}." if problems else ""
    raise no_profile(path.name, "registers", tried, f"{shown}.{extra}", company)


def best_fit(
    book: Workbook, tried: list[Profile], problems: list[str] | None = None
) -> tuple[Profile, dict[str, tuple]] | None:
    """The profile that fits `book` best (the first on a tie) and each sheet kind's sheet and
    header; None when none fits (the reasons in `problems`)."""
    notes = problems if problems is not None else []
    fitting = [(p, found) for p in tried if (found := _fitting(book, p, notes))]
    if not fitting:
        return None
    return max(fitting, key=lambda hit: _fit(hit[0], hit[1]))


def _part(profile: Profile, part: str) -> Profile:
    return replace_profile(
        profile, columns=profile.parts[part], required=frozenset(REGISTER_REQUIRED[part])
    )


def _fit(profile: Profile, found: dict[str, tuple]) -> tuple[int, int]:
    """(fields found over both sheets, minus the mapped fields not found)."""
    got = sum(len(set(cols.values())) for _, (_, cols) in found.values())
    mapped = sum(len(set(c.values())) for c in profile.parts.values())
    return got, got - mapped


def _find_parts(book: Workbook, profile: Profile, problems: list[str]) -> dict[str, tuple]:
    """For each sheet kind of the profile, the one sheet and header that fit it."""
    found = {}
    for part in profile.parts:
        sub = _part(profile, part)
        hits = [(s, h) for s in book.worksheets if (h := _header(s, sub)) is not None]
        if len(hits) > 1:
            names = ", ".join(repr(s.title) for s, _ in hits)
            problems.append(f"{profile.name}: the {part} headers are on several sheets ({names})")
        if len(hits) == 1:
            found[part] = hits[0]
    return found


def _apart(found: dict[str, tuple]) -> bool:
    """True when each sheet kind was found on a sheet of its own."""
    return len({sheet.title for sheet, _ in found.values()}) == len(found)


def fits(book: Workbook, profile: Profile) -> bool:
    """True when each sheet kind of the registers profile has its header on a sheet of its own in
    `book` (the test `_read_profile` uses)."""
    found = _find_parts(book, profile, [])
    return len(found) == len(profile.parts) and _apart(found)


def _fitting(book: Workbook, profile: Profile, problems: list[str]) -> dict[str, tuple]:
    """Each sheet kind's sheet and header when the profile fits the workbook and has rows under
    each; else empty, with the reason in `problems`."""
    found = _find_parts(book, profile, problems)
    if len(found) != len(profile.parts):
        return {}
    if not _apart(found):
        problems.append(f"{profile.name}: one sheet has both the sales and purchase headers")
        return {}
    empty = [
        part for part, (sheet, (first, cols)) in found.items() if not _rows(sheet, first, cols)
    ]
    if empty:
        problems.append(f"{profile.name}: no rows below the {', '.join(empty)} column header")
        return {}
    return found


def _table(
    path: Path,
    profile: Profile,
    found: dict[str, tuple],
    unit: tuple[GivenUnit | None, str | None],
) -> RegisterTable:
    given, company = unit
    rows = {part: _rows(sheet, first, cols) for part, (sheet, (first, cols)) in found.items()}
    lines = [
        t for part, (s, (first, _)) in found.items() for t in _lines(s, first, _part(profile, part))
    ]
    rupees, unit_from = resolve_unit(lines, profile, given, path.name, company)
    headers = tuple(
        h
        for part, (s, (first, _)) in found.items()
        for h in header_texts(s, first, _part(profile, part))
    )
    return RegisterTable(replace_profile(profile, unit=rupees), rows, headers, unit_from)

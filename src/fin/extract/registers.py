"""Read a billing-system registers workbook (a sales sheet and a purchase sheet) with a profile.

A `registers` profile (`fin.extract.profiles`) gives the headers of each sheet kind.
`read_registers` finds, for each kind, the one sheet that has all of that kind's headers (the column
header may be on any of the first rows; of the profiles that fit, the one that maps the most columns
is used) and returns its non-blank rows with sheet and row number, as
`fin.extract.ledger` does for Tally exports. What the rows mean is `fin.diligence.registers`'s.

E807 when no profile fits, with the title and header lines of every sheet listed (never data rows,
which hold names) so Claude can write a profile; also when a kind is
found on more than one sheet, or one sheet fits both kinds.
"""

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from fin.audit.errors import LayoutUnknown
from fin.extract.excel import open_workbook
from fin.extract.ledger import SheetRow, _header, _rows, _top_rows
from fin.extract.profiles import Profile, load_profile, profiles_for


@dataclass(frozen=True)
class RegisterTable:
    profile: Profile
    rows: dict[str, list[SheetRow]]


def read_registers(path: Path, profile_name: str | None = None) -> RegisterTable:
    """The rows of `path` read with the named `registers` profile, or the first one that fits."""
    if profile_name is not None:
        candidates = [load_profile(profile_name)]
        if candidates[0].kind != "registers":
            raise LayoutUnknown(
                f"column profile {profile_name!r} reads {candidates[0].kind}, not registers"
            )
    else:
        # the fitting profile that maps the most columns wins (billing_registers_gst before
        # billing_registers, whose columns it holds)
        candidates = sorted(
            profiles_for("registers"), key=lambda p: -sum(len(c) for c in p.parts.values())
        )
    book = open_workbook(path, data_only=True)
    problems: list[str] = []
    for profile in candidates:
        table = _read_profile(book, profile, problems)
        if table is not None:
            return table
    names = ", ".join(p.name for p in candidates) or "none"
    shown = "; ".join(f"sheet {s.title!r}: " + " / ".join(_top_rows(s)) for s in book.worksheets)
    extra = f" Problems: {'; '.join(problems)}." if problems else ""
    raise LayoutUnknown(
        f"{path.name}: no registers column profile matches its headers (tried: {names}).{extra} "
        f"Title and header lines: {shown or 'none'}. Write a profile in templates/profiles/ "
        "(docs/development.md) and ingest again with --profile"
    )


def _with_columns(profile: Profile, columns: Any) -> Profile:
    values = {f.name: getattr(profile, f.name) for f in fields(profile)}
    return Profile(**{**values, "columns": columns})


def _find_parts(book: Workbook, profile: Profile, problems: list[str]) -> dict[str, tuple]:
    """For each sheet kind of the profile, the one sheet and header that fit it."""
    found = {}
    for part, columns in profile.parts.items():
        sub = _with_columns(profile, columns)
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


def _read_profile(book: Workbook, profile: Profile, problems: list[str]) -> RegisterTable | None:
    """The table when the profile fits the workbook; else None, with the reason in `problems`."""
    found = _find_parts(book, profile, problems)
    if len(found) != len(profile.parts):
        return None
    if not _apart(found):
        problems.append(f"{profile.name}: one sheet has both the sales and purchase headers")
        return None
    rows = {part: _rows(sheet, first, cols) for part, (sheet, (first, cols)) in found.items()}
    if all(rows.values()):
        return RegisterTable(profile, rows)
    empty = ", ".join(part for part, r in rows.items() if not r)
    problems.append(f"{profile.name}: no rows below the {empty} column header")
    return None

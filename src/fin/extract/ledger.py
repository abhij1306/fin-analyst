"""Read a tabular source file (a Tally Trial Balance or Ledger Vouchers export) with a profile.

`read_table` finds, on each sheet, the column header the profile names (`fin.extract.profiles`),
reads the period covered from the header lines above it, and returns every non-blank row below it
with its sheet and row number, its cells by field, and the name cell's bold and indent (a trial
balance tells group rows from ledger rows by them). What the rows mean is `fin.diligence.tally`'s.

The profile named is used; else, of the confirmed profiles in the data folder and the shipped
ones (`fin.extract.profile_store`), the one that finds the most of its fields in the file's
headers (a data-folder profile first on a tie). A profile is found when the headers of its kind's
required fields are; its optional fields are read when their header is there. E807 when none
matches: the message lists the title and column header lines (never data rows) and the command
for Claude to propose a profile. E808 when no header line gives the period, or sheets give
different periods.

The unit of the amounts: a unit line above the column header ("Rs. in Lakhs", read with
`unit_in`), else the profile's `unit` (the user confirmed it), else the user's answer
(`--unit`). The file's own unit line wins: a profile unit or `--unit` against it is a finding
(`fin.unread`), as is a file with no unit anywhere, whose amounts load as printed (rupees) until
the user gives the unit. A text date two of the profile's formats read differently is read with
the first format, also a finding.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.actor import label
from fin.audit.errors import SourcePeriodInvalid
from fin.extract.excel import open_workbook, parse_number
from fin.extract.profile_store import Choice, candidates
from fin.extract.profiles import Profile, as_argument, no_profile, norm, replace_profile
from fin.extract.units import parse_figure, rupees_per_unit, to_rupees, unit_in
from fin.ingest_read import GivenUnit
from fin.unread import note

HEADER_SEARCH_ROWS = 60
SHOWN_ROWS = 12
DATE_TEXT = re.compile(r"\d{1,4}[-/. ]\w{1,9}[-/. ]\d{2,4}")


@dataclass(frozen=True)
class SheetRow:
    sheet: str
    row: int
    cells: dict[str, Any]
    bold: bool
    indent: float


Header = tuple[str, str | None]


@dataclass(frozen=True)
class Table:
    """`profile` carries the unit used (`unit_from` says where it came from); `headers` is the
    first sheet's column header: (printed text, field or None when unmapped)."""

    profile: Profile
    start: date
    end: date
    rows: list[SheetRow]
    lines: tuple[str, ...] = ()
    headers: tuple[Header, ...] = ()
    unit_from: str = ""


def _merged(sheet: Worksheet) -> dict[tuple[int, int], Any]:
    """(row, column) -> value of every cell inside a merged range near the top of the sheet."""
    filled = {}
    for span in sheet.merged_cells.ranges:
        if span.min_row > HEADER_SEARCH_ROWS + 5:
            continue
        value = sheet.cell(span.min_row, span.min_col).value
        for row in range(span.min_row, span.max_row + 1):
            for column in range(span.min_col, span.max_col + 1):
                filled[(row, column)] = value
    return filled


def _header(sheet: Worksheet, profile: Profile) -> tuple[int, dict[int, str]] | None:
    """(first data row, column -> field) where the headers of the profile's required fields are
    found (every mapped field when it names none), else None."""
    if not profile.columns:
        return None
    needed = profile.required or set(profile.columns.values())
    merged = _merged(sheet)
    width = min(sheet.max_column, 60)
    for top in range(1, min(sheet.max_row, HEADER_SEARCH_ROWS) + 1):
        found = _columns_at(sheet, merged, top, profile, width)
        if needed <= set(found.values()):
            return top + profile.header_rows, found
    return None


Found = list[tuple[Worksheet, tuple[int, dict[int, str]]]]


def _found(book: Workbook, profile: Profile) -> Found:
    return [(s, h) for s in book.worksheets if (h := _header(s, profile)) is not None]


def fit(found: Found, profile: Profile) -> tuple[int, int]:
    """How well a profile fits: (fields found, minus the mapped fields not found)."""
    fields = {f for _, (_, columns) in found for f in columns.values()}
    return len(fields), len(fields) - len(set(profile.columns.values()))


def best(book: Workbook, profiles: list[Profile]) -> tuple[Profile, Found] | None:
    """The profile that fits `book` best (`fit`; the first on a tie), with where it was found."""
    hits = [(p, found) for p in profiles if (found := _found(book, p))]
    if not hits:
        return None
    return max(hits, key=lambda hit: fit(hit[1], hit[0]))


def header_texts(sheet: Worksheet, first: int, profile: Profile) -> tuple[Header, ...]:
    """Each non-blank column header of the row above `first`: (text as printed, field or
    None)."""
    merged = _merged(sheet)
    top = first - profile.header_rows
    out = []
    for column in range(1, min(sheet.max_column, 60) + 1):
        text = _header_text(sheet, merged, top, column, profile.header_rows)
        if text:
            printed = _header_text(sheet, merged, top, column, profile.header_rows, _printed)
            out.append((printed, profile.columns.get(text)))
    return tuple(out)


def _printed(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _header_text(
    sheet: Worksheet,
    merged: dict[tuple[int, int], Any],
    top: int,
    column: int,
    rows: int,
    clean: Callable[[Any], str] = norm,
) -> str:
    """The header text of a column over `rows` rows from `top`, repeated lines once."""
    parts: list[str] = []
    for row in range(top, top + rows):
        text = clean(merged.get((row, column), sheet.cell(row, column).value))
        if text and (not parts or parts[-1] != text):
            parts.append(text)
    return " ".join(parts)


def _columns_at(
    sheet: Worksheet, merged: dict[tuple[int, int], Any], top: int, profile: Profile, width: int
) -> dict[int, str]:
    """column -> field for the profile's headers found in the rows from `top`."""
    found: dict[int, str] = {}
    for column in range(1, width + 1):
        text = _header_text(sheet, merged, top, column, profile.header_rows)
        field = profile.columns.get(text)
        if field is not None and field not in found.values():
            found[column] = field
    return found


def _strptime(text: str, form: str) -> date | None:
    try:
        return datetime.strptime(text, form).date()
    except ValueError:
        return None


def parse_date(value: Any, profile: Profile, where: str = "") -> date | None:
    """A date cell (an Excel date, or text in one of the profile's date formats), else None. When
    two of the formats read the text as different dates, the first format's (noted)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    read = [(form, day) for form in profile.date_format if (day := _strptime(text, form))]
    if len({day for _, day in read}) > 1:
        (f1, d1), (f2, d2) = read[0], next(r for r in read if r[1] != read[0][1])
        note(
            where,
            "date_ambiguous",
            f"{where + ': ' if where else ''}the date {text!r} reads as {d1} with {f1} and as {d2} "
            f"with {f2} (profile {profile.name}); loaded as {d1}. To read it otherwise, list one "
            "format for this export in a new profile (fin profile propose)",
            text,
        )
    return read[0][1] if read else None


def amount(value: Any, profile: Profile, where: str) -> Decimal:
    """An amount cell in rupees, rounded half up to the paisa like every figure (`to_rupees`):
    blank is 0. Unreadable when it is not a number."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0.00")
    _, number = parse_number(value, where)
    return to_rupees(number, profile.unit or 1)


def _period(sheet: Worksheet, first_data_row: int, profile: Profile) -> tuple[date, date] | None:
    """The period a header line above the column header names ("1-Apr-2024 to 31-Mar-2025")."""
    pattern = profile.period
    if pattern is None:
        return None
    for row in sheet.iter_rows(max_row=max(first_data_row - profile.header_rows - 1, 0)):
        for cell in row:
            if cell.value is None:
                continue
            match = pattern.search(str(cell.value))
            found = _period_of(match, pattern, profile) if match is not None else None
            if found is not None:
                return found
    return None


def _period_of(
    match: re.Match[str], pattern: re.Pattern[str], profile: Profile
) -> tuple[date, date] | None:
    if "date" in pattern.groupindex:
        day = parse_date(match.group("date"), profile)
        return (day, day) if day is not None else None
    start, end = (parse_date(match.group(g), profile) for g in ("start", "end"))
    return (start, end) if start is not None and end is not None else None


def cell_text(value: Any) -> str:
    """A cell as text for header-line patterns: an integer as digits, a float with two decimals
    (an opening balance), anything else with spaces collapsed; '' for blank."""
    if value is None or isinstance(value, bool):
        return "" if value is None else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.2f}"
    return " ".join(str(value).split())


def _lines(sheet: Worksheet, first_data_row: int, profile: Profile) -> list[str]:
    """The text of each non-blank row above the column header (a bank statement's account number,
    currency and opening balance), its cells joined with spaces."""
    out = []
    for row in sheet.iter_rows(max_row=max(first_data_row - profile.header_rows - 1, 0)):
        cells = [cell_text(c.value) for c in row]
        if any(cells):
            out.append(" ".join(c for c in cells if c))
    return out


def _rows(sheet: Worksheet, first: int, columns: dict[int, str]) -> list[SheetRow]:
    lead = min(columns)
    out = []
    for number, cells in enumerate(sheet.iter_rows(min_row=first), start=first):
        values = {field: cells[c - 1].value for c, field in columns.items() if c <= len(cells)}
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in values.values()):
            continue
        cell = cells[lead - 1]
        out.append(
            SheetRow(
                sheet.title,
                number,
                values,
                bool(cell.font and cell.font.b),
                float(cell.alignment.indent or 0) if cell.alignment else 0.0,
            )
        )
    return out


def is_data(value: Any) -> bool:
    """A number, a date, or a figure or date written as text: a cell only data rows hold."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int | float | date):
        return True
    text = str(value).strip()
    return parse_figure(text) is not None or DATE_TEXT.fullmatch(text) is not None


def _top_rows(sheet: Worksheet) -> list[str]:
    """The title and column header lines: the rows above the first row holding a number, a date or
    a figure, ending before a one-cell row below a wider one (a ledger block's heading). Data
    rows are never listed."""
    lines, widest = [], 0
    for row in sheet.iter_rows(max_row=HEADER_SEARCH_ROWS):
        values = [c.value for c in row if c.value is not None and str(c.value).strip()]
        if any(is_data(v) for v in values) or (len(values) == 1 and widest > 1):
            break
        widest = max(widest, len(values))
        if values:
            texts = (" ".join(str(v).split()) for v in values)
            lines.append(f"row {row[0].row}: {' | '.join(texts)}")
    return lines[:SHOWN_ROWS]


def read_table(
    path: Path,
    kind: str,
    profile: Choice = None,
    *,
    root: Path | None = None,
    given: GivenUnit | None = None,
    company: str | None = None,
) -> Table:
    """The rows of `path` read with the profile chosen (a name or a draft), or the best of the
    kind's confirmed and shipped profiles (`root`: the data folder; None: shipped only).
    `given`: the user's answer to "which unit?"; `company`: named in E807's command. E101/E102
    (unreadable), E107, E807, E808."""
    tried = candidates(root, kind, profile)
    book = open_workbook(path, data_only=True)
    hit = best(book, tried)
    if hit is not None:
        return _table(path, hit[0], hit[1], (given, company))
    shown = "; ".join(f"sheet {s.title!r}: " + " / ".join(_top_rows(s)) for s in book.worksheets)
    raise no_profile(path, kind, tried, shown, company)


def resolve_unit(
    lines: Sequence[str],
    profile: Profile,
    given: GivenUnit | None,
    path: Path,
    company: str | None = None,
) -> tuple[int, str]:
    """(rupees per unit, where it came from) for the amounts of `path` (module docstring). A bank
    statement is in its own currency: 1, from its profile. `company` fills the command the
    finding for a file with no unit names."""
    name = path.name
    if profile.kind == "bank":
        return 1, f"profile {profile.name} (a bank statement is in its own currency)"
    line = next((t for t in lines if unit_in(t) is not None), None)
    if line is not None:
        found = rupees_per_unit(unit_in(line) or "rupees")
        if profile.unit is not None and profile.unit != found:
            note(
                name,
                "unit_differs",
                f"{name}: its unit line {line!r} gives {found} rupees per unit, the profile "
                f"{profile.name} {profile.unit}; loaded with the file's unit line",
                line,
            )
        _check_given(given, found, f"its unit line {line!r}", name)
        return found, f"the file's unit line {line!r}"
    if profile.unit is not None:
        _check_given(given, profile.unit, f"the profile {profile.name}", name)
        return profile.unit, f"profile {profile.name}"
    if given is not None:
        return rupees_per_unit(given.unit), f"--unit {given.unit}, given by {label(given.by)}"
    note(
        name,
        "unit_not_stated",
        f"{name}: no unit line above its column header and the profile {profile.name} states no "
        "unit; its amounts are loaded as printed, in rupees. Ask the user which unit they are in; "
        "to load it in that unit, delete this file and load it again with --unit "
        f"(fin ingest {company or '<company>'} {as_argument(path)} --kind {profile.kind} "
        "--unit lakhs|crores|millions|thousands|rupees)",
    )
    return 1, "no unit stated: amounts as printed"


def _check_given(given: GivenUnit | None, found: int, source: str, name: str) -> None:
    """Note a --unit answer that differs from the unit the file or its profile states (which is
    used)."""
    if given is not None and rupees_per_unit(given.unit) != found:
        note(
            name,
            "unit_differs",
            f"{name}: --unit {given.unit} was given, but {source} gives {found} rupees per unit; "
            f"loaded with {source}",
        )


def _periods(path: Path, profile: Profile, headers: Found) -> tuple[date, date]:
    """The one period the header lines above the sheets' column headers state. E808."""
    periods = set()
    for sheet, (first, _) in headers:
        period = _period(sheet, first, profile)
        if period is None:
            raise SourcePeriodInvalid(
                f"{path.name} sheet {sheet.title!r}: no header line above the column header gives "
                f"the period covered (profile {profile.name}, pattern "
                f"{profile.period and profile.period.pattern!r})"
            )
        periods.add(period)
    if len(periods) > 1:
        found = ", ".join(f"{a} to {b}" for a, b in sorted(periods))
        raise SourcePeriodInvalid(f"{path.name}: its sheets cover different periods ({found})")
    ((start, end),) = periods
    return start, end


def read_period(path: Path, profile: Profile) -> tuple[date, date]:
    """The period `path` states, read with `profile` as `read_table` reads it, without its rows
    or unit (a data-room plan shows the period before the user is asked the unit). E807, E808."""
    book = open_workbook(path, data_only=True)
    hit = best(book, [profile])
    if hit is None:
        raise no_profile(path, profile.kind, [profile], "", None)
    return _periods(path, profile, hit[1])


def _table(
    path: Path, profile: Profile, headers: Found, unit: tuple[GivenUnit | None, str | None]
) -> Table:
    given, company = unit
    start, end = _periods(path, profile, headers)
    rows = [r for sheet, (first, columns) in headers for r in _rows(sheet, first, columns)]
    lines = [t for sheet, (first, _) in headers for t in _lines(sheet, first, profile)]
    rupees, unit_from = resolve_unit(lines, profile, given, path, company)
    sheet, (first, _) = headers[0]
    return Table(
        replace_profile(profile, unit=rupees),
        start,
        end,
        rows,
        tuple(lines),
        header_texts(sheet, first, profile),
        unit_from,
    )

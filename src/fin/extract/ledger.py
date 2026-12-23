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
for Claude to propose a profile. E808 when no header line gives the period (a bank statement then
takes its first and last line's date), or sheets give different periods (a payroll workbook with a
sheet per month loads the last month, a GST workbook its months together).

The unit of the amounts: a unit line above the column header ("Rs. in Lakhs", read with
`unit_in`), else the user's answer (`--unit`), else the profile's `unit` (the user confirmed it).
The file's own unit line wins: a profile unit or `--unit` against it is a finding (`fin.unread`),
as is a file with no unit anywhere, whose amounts load as printed (rupees), held, until the user
loads it again with `--unit`. A text date two of the profile's formats read differently is read with
the first format, also a finding.
"""

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.actor import label
from fin.audit.errors import SourcePeriodInvalid
from fin.extract.excel import open_workbook
from fin.extract.headers import Header, find_header, header_texts
from fin.extract.profile_store import Choice, candidates
from fin.extract.profiles import Profile, as_argument, no_profile, norm, replace_profile
from fin.extract.shown import SEARCH_ROWS, shown
from fin.extract.units import rupees_per_unit, source_figure, to_rupees, unit_in
from fin.ingest_read import GivenUnit
from fin.periods import month_end
from fin.unread import Unreadable, note

SIDED = {"trial_balance": ("balance",), "bank": ("amount", "balance")}
SIDE_FORMAT = re.compile(r"\b(dr|cr)\W*$", re.I)
SIDE_WORDS = {"cr": "cr", "c": "cr", "credit": "cr", "deposit": "cr",
              "dr": "dr", "d": "dr", "debit": "dr", "withdrawal": "dr"}  # fmt: skip
COUNTERPART = re.compile(r"(?:to|by|dr|cr)\.?", re.I)


@dataclass(frozen=True)
class SheetRow:
    sheet: str
    row: int
    cells: dict[str, Any]
    bold: bool
    indent: float


@dataclass(frozen=True)
class Table:
    """`profile` carries the unit used (`unit_from` says where it came from); `headers` is the
    first sheet's column header: (printed text, field or None when unmapped); `above`: each
    sheet's lines above its column header; `said`: what the load tells the user about the reading
    (`columns_said`, a period taken from the lines)."""

    profile: Profile
    start: date
    end: date
    rows: list[SheetRow]
    lines: tuple[str, ...] = ()
    headers: tuple[Header, ...] = ()
    unit_from: str = ""
    above: dict[str, tuple[str, ...]] = field(default_factory=dict)
    said: tuple[str, ...] = ()


Found = list[tuple[Worksheet, tuple[int, dict[int, str]]]]


def _found(book: Workbook, profile: Profile) -> Found:
    return [(s, h) for s in book.worksheets if (h := find_header(s, profile)) is not None]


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


def _figure(value: Any, where: str) -> tuple[Decimal, str]:
    """A number cell, or an amount as text, and its Dr or Cr ('dr', 'cr', '')."""
    if isinstance(value, bool):
        raise Unreadable(f"{where}: TRUE/FALSE where a number was expected")
    if isinstance(value, int | float):
        return Decimal(repr(value)), ""
    found = source_figure(str(value))
    if found is None:
        raise Unreadable(f"{where}: {str(value).strip()!r} is not a number")
    return found


def number(value: Any, where: str, side: str = "") -> Decimal:
    """A number cell (`source_figure`). Unreadable when it is not a number, or is marked Dr or Cr
    in a column of the other `side` or of none: fin does not guess what the mark reverses."""
    figure, mark = _figure(value, where)
    if mark not in ("", side):
        raise Unreadable(f"{where}: {str(value).strip()!r} is marked {mark.capitalize()}")
    return figure


def amount(value: Any, profile: Profile, where: str, side: str = "") -> Decimal:
    """An amount cell in rupees, rounded half up to the paisa like every figure (`to_rupees`):
    blank is 0. `side`: 'dr' or 'cr' for a debit or credit column. Unreadable: see `number`."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0.00")
    return to_rupees(number(value, where, side), profile.unit or 1)


def signed(value: Any, profile: Profile, where: str, plus: str, mark: Any = None) -> Decimal:
    """An amount cell in rupees that is positive on the side `plus` ('dr' or 'cr') and negative on
    the other: the side is the cell's own Dr or Cr, else `mark` (the Dr/Cr column's cell), else
    the figure's sign. Blank is 0. Unreadable for a mark that names no side."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0.00")
    figure, side = _figure(value, where)
    if mark is not None and not side:
        side = SIDE_WORDS.get(norm(mark).rstrip("."), "")
        if not side:
            raise Unreadable(f"{where}: {str(mark).strip()!r} is neither debit nor credit")
    rupees = to_rupees(figure, profile.unit or 1)
    return rupees if side in ("", plus) else -rupees


def _period(lines: Sequence[str], profile: Profile) -> tuple[date, date] | None:
    """The period the header lines name ("1-Apr-2024 to 31-Mar-2025"): in one line, else over
    several ("Start Date : 1 Apr 2024", then "End Date : 31 Mar 2025")."""
    pattern = profile.period
    if pattern is None:
        return None
    matches = (pattern.search(text) for text in (*lines, " ".join(lines)))
    return next((p for m in matches if m and (p := _period_of(m, pattern, profile))), None)


def _period_of(
    match: re.Match[str], pattern: re.Pattern[str], profile: Profile
) -> tuple[date, date] | None:
    """The dates of a period match: `start` and `end`; one `date` (its month's end when the format
    has no day); or `year` and `month`, as the GST portal prints them ("2024-25", "April")."""
    found = match.groupdict()
    if found.get("month"):
        day = _strptime(f"{found['month'][:3]} {found['year']}", "%b %Y")
        if day is not None and day.month < 4:
            day = day.replace(year=day.year + 1)
        return (day, month_end(day)) if day is not None else None
    if "date" in pattern.groupindex:
        day = parse_date(match.group("date"), profile)
        if day is not None and not any("%d" in form for form in profile.date_format):
            day = month_end(day)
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


def _lines(sheet: Worksheet, first_data_row: int, profile: Profile) -> tuple[str, ...]:
    """The text of each non-blank row above the column header (a bank statement's account number,
    currency and opening balance), its cells joined with spaces; a date cell is in the profile's
    date format."""
    form = profile.date_format[0]
    out = []
    for row in sheet.iter_rows(max_row=max(first_data_row - profile.header_rows - 1, 0)):
        cells = [
            c.value.strftime(form) if isinstance(c.value, date) else cell_text(c.value) for c in row
        ]
        if any(cells):
            out.append(" ".join(c for c in cells if c))
    return tuple(out)


def _filed(cell: Any) -> Any:
    """A cell's value; a number whose format prints Dr or Cr (Tally's closing balance) as the text
    it shows."""
    value = cell.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return value
    sections = str(cell.number_format).split(";")
    negative = value < 0 and len(sections) > 1
    mark = SIDE_FORMAT.search(sections[1 if negative else 0])
    return value if mark is None else f"{-value if negative else value} {mark.group(1)}"


def _together(values: list[Any]) -> Any:
    """The value of the columns under one merged header: the one that is filled, or their texts
    joined without a leading To, By, Dr or Cr."""
    filled = [v for v in values if v is not None and str(v).strip()]
    if len(filled) > 1 and COUNTERPART.fullmatch(str(filled[0]).strip()):
        filled = filled[1:]
    if len(filled) < 2:
        return filled[0] if filled else None
    return " ".join(cell_text(v) for v in filled)


def _labels(sheet: Worksheet, first: int, profile: Profile) -> set[str]:
    """The header's own cell texts: a row of these alone is the header printed again."""
    top = max(first - profile.header_rows, 1)
    rows = sheet.iter_rows(min_row=top, max_row=first - 1, values_only=True)
    return {norm(v) for row in rows for v in row if v is not None}


def _reader(at: list[int], sided: bool) -> Callable[[Sequence[Any]], Any]:
    """How a field's value is taken from a row's cells: its column's (0-based), or the columns'
    under one merged header."""
    if len(at) > 1:
        return lambda cells: _together([cells[i].value for i in at])
    (only,) = at
    return (lambda cells: _filed(cells[only])) if sided else (lambda cells: cells[only].value)


def _rows(
    sheet: Worksheet, first: int, columns: dict[int, str], profile: Profile
) -> Iterator[SheetRow]:
    """The non-blank rows below the column header, a repeat of the header left out."""
    lead = min(columns)
    places: dict[str, list[int]] = {}
    for column, name in columns.items():
        places.setdefault(name, []).append(column - 1)
    sided, labels = SIDED.get(profile.kind, ()), _labels(sheet, first, profile)
    readers = {name: _reader(at, name in sided) for name, at in places.items()}
    for row, cells in enumerate(sheet.iter_rows(min_row=first), start=first):
        values = {name: read(cells) for name, read in readers.items()}
        filled = [v for v in values.values() if v is not None and str(v).strip()]
        if not filled or all(isinstance(v, str) and norm(v) in labels for v in filled):
            continue
        cell = cells[lead - 1]
        yield SheetRow(
            sheet.title,
            row,
            values,
            bool(cell.font and cell.font.b),
            float(cell.alignment.indent or 0) if cell.alignment else 0.0,
        )


def columns_said(book: Workbook, read: set[str], headers: Sequence[Header]) -> list[str]:
    """The columns and the filled sheets a load leaves out, for the user to see."""
    unmapped = [repr(text) for text, name in headers if name is None]
    left = [s.title for s in book.worksheets if s.title not in read and _is_filled(s)]
    out = [f"columns not mapped (not stored): {', '.join(unmapped)}"] if unmapped else []
    return out + ([f"sheets not read (no matching header): {', '.join(left)}"] if left else [])


def _is_filled(sheet: Worksheet) -> bool:
    return any(v is not None for row in sheet.iter_rows(values_only=True) for v in row)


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
    `given`: the unit the user gave; `company`: named in E807's command. E101/E102
    (unreadable), E107, E807, E808."""
    tried = candidates(root, kind, profile)
    book = open_workbook(path, data_only=True)
    hit = best(book, tried)
    if hit is not None:
        return _table(path, book, hit, (given, company))
    raise no_profile(path, kind, tried, shown(book), company)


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
    if given is not None:
        return rupees_per_unit(given.unit), f"--unit {given.unit}, given by {label(given.by)}"
    if profile.unit is not None:
        return profile.unit, f"profile {profile.name}"
    note(
        name,
        "unit_not_stated",
        f"{name}: no unit line above its column header and the profile {profile.name} states no "
        "unit; its amounts are loaded as printed, in rupees, and the file is held. Ask the user "
        "which unit they are in and load it again in that unit (it supersedes this copy): "
        f"fin ingest {company or '<company>'} {as_argument(path)} --kind {profile.kind} "
        "--unit lakhs|crores|millions|thousands|rupees",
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


def _periods(path: Path, book: Workbook, profile: Profile, headers: Found) -> dict[str, Any]:
    """sheet -> the period (start, end) its header lines state, else the one a sheet without the
    table states (the GST portal's "Read me"). E808 when neither does; a bank statement may state
    none (its sheets are then left out)."""
    tables = {sheet.title for sheet, _ in headers}
    cover = [
        " ".join(cell_text(v) for v in row if v is not None)
        for s in book.worksheets
        if s.title not in tables
        for row in s.iter_rows(max_row=SEARCH_ROWS, values_only=True)
    ]
    out = {}
    for sheet, (first, _) in headers:
        lines = _lines(sheet, first, profile)
        period = _period(lines, profile) or _period(cover, profile)
        if period is not None:
            out[sheet.title] = period
        elif profile.kind != "bank":
            raise SourcePeriodInvalid(
                f"{path.name} sheet {sheet.title!r}: no header line above the column header gives "
                f"the period covered (profile {profile.name}, pattern "
                f"{profile.period and profile.period.pattern!r}). If a line does give it in "
                "another form, propose a copy of the profile with that period and date_format "
                "(fin profile propose)"
            )
    return out


def _one_period(path: Path, profile: Profile, periods: dict[str, Any]) -> tuple[date, date]:
    """The one period of the sheets, a payroll workbook's last month of several, the months of a
    GST workbook together. E808."""
    found = sorted(set(periods.values()))
    if profile.kind == "gst":
        return found[0][0], max(end for _, end in found)
    if profile.kind == "payroll" or len(found) == 1:
        return found[-1]
    listed = ", ".join(f"{a} to {b}" for a, b in found)
    raise SourcePeriodInvalid(f"{path.name}: its sheets cover different periods ({listed})")


def read_period(path: Path, profile: Profile) -> tuple[date, date] | None:
    """The period `path` states, read with `profile` as `read_table` reads it, without its rows
    or unit (a data-room plan shows the period before the user is asked the unit); None for a bank
    statement that states none. E807, E808."""
    book = open_workbook(path, data_only=True)
    hit = best(book, [profile])
    if hit is None:
        raise no_profile(path, profile.kind, [profile], "", None)
    periods = _periods(path, book, profile, hit[1])
    return _one_period(path, profile, periods) if periods else None


def _row_dates(path: Path, rows: list[SheetRow], profile: Profile) -> tuple[date, date]:
    """The first and last date of a bank statement's lines. E808 when it has none."""
    days = [d for r in rows if (d := parse_date(r.cells.get("date"), profile)) is not None]
    if not days:
        raise SourcePeriodInvalid(
            f"{path.name}: no header line gives the period covered and no line has a date in the "
            f"profile's format ({profile.formats}, profile {profile.name})"
        )
    return min(days), max(days)


def _table(
    path: Path,
    book: Workbook,
    hit: tuple[Profile, Found],
    unit: tuple[GivenUnit | None, str | None],
) -> Table:
    (profile, headers), (given, company) = hit, unit
    periods = _periods(path, book, profile, headers)
    span, said = _one_period(path, profile, periods) if periods else None, []
    if span is not None and profile.kind == "payroll":
        others = [name for name, period in periods.items() if period != span]
        headers = [h for h in headers if h[0].title not in others]
        if others:
            said.append(
                f"the last month is loaded as the snapshot ({span[1]}); earlier sheets not loaded: "
                + ", ".join(others)
            )
    rows = [r for sheet, (first, cols) in headers for r in _rows(sheet, first, cols, profile)]
    if span is None:
        span = _row_dates(path, rows, profile)
        said.append("no header line states the period: it is the first and last line's date")
    above = {sheet.title: _lines(sheet, first, profile) for sheet, (first, _) in headers}
    lines = tuple(t for texts in above.values() for t in texts)
    rupees, unit_from = resolve_unit(lines, profile, given, path, company)
    sheet, (first, _) = headers[0]
    printed = header_texts(sheet, first, profile)
    return Table(
        replace_profile(profile, unit=rupees),
        *span,
        rows,
        lines,
        printed,
        unit_from,
        above,
        (*said, *columns_said(book, {*periods, *above}, printed)),
    )

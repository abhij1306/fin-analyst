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
that drafts a profile. E808 when no header line gives the period or date and the user gave none
(`--as-on`; a bank statement then takes its first and last line's date). A workbook whose sheets
give different periods (a fixed-asset register with a sheet per year) is a table for each; a payroll
workbook with a sheet per month loads the last month, a GST return its months together.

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
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.actor import label
from fin.audit.errors import SourcePeriodInvalid
from fin.extract.excel import open_workbook
from fin.extract.headers import Header, find_header, header_texts
from fin.extract.profile_fields import GST_RETURNS
from fin.extract.profile_store import Choice, candidates
from fin.extract.profiles import Profile, as_argument, no_profile, norm, replace_profile
from fin.extract.returns import return_named
from fin.extract.shown import SEARCH_ROWS, shown
from fin.extract.source_period import cell_text, parse_date, period_in
from fin.extract.units import rupees_per_unit, source_figure, to_rupees, unit_in
from fin.ingest_read import GivenUnit
from fin.unread import Unreadable, note

SIDED = {"trial_balance": ("balance", "opening"), "bank": ("amount", "balance")}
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
    label: str = ""

    def is_named(self, names: frozenset[str]) -> bool:
        """Whether the row's first filled cell, in a column the profile maps or not, is one of
        `names` (its total rows)."""
        return self.label in names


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

    @property
    def fields(self) -> set[str]:
        """The fields the file has a column for."""
        found = {name for _, name in self.headers if name is not None}
        return found or set(self.profile.columns.values())


Found = list[tuple[Worksheet, tuple[int, dict[int, str]]]]


def _found_on(sheet: Worksheet, profile: Profile) -> Found:
    header = find_header(sheet, profile)
    return [] if header is None else [(sheet, header)]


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
            next(
                (norm(c.value) for c in cells if c.value is not None and str(c.value).strip()), ""
            ),
        )


def columns_said(profile: Profile, headers: Sequence[Header]) -> list[str]:
    """The columns a load leaves out, and the fields the file has no column for."""
    unmapped = [repr(text) for text, name in headers if name is None]
    out = [f"columns not mapped (not stored): {', '.join(unmapped)}"] if unmapped else []
    found = {name for _, name in headers if name is not None}
    blank = ", ".join(f.replace("_", " ") for f in profile.absent(found))
    return out + ([f"not in the file, left blank: {blank}"] if blank else [])


def _left(book: Workbook, read: set[str]) -> list[str]:
    """The filled sheets a load leaves out, for the user to see."""
    left = [s.title for s in book.worksheets if s.title not in read and _is_filled(s)]
    return [f"sheets not read (no matching header): {', '.join(left)}"] if left else []


def _is_filled(sheet: Worksheet) -> bool:
    return any(v is not None for row in sheet.iter_rows(values_only=True) for v in row)


@dataclass(frozen=True)
class Given:
    """What the user says of a file it does not state: the unit of its amounts, and the date it is
    as on (its period's last day, `--as-on`)."""

    unit: GivenUnit | None = None
    as_on: date | None = None


NOTHING_GIVEN = Given()


def read_table(
    path: Path,
    kind: str,
    profile: Choice = None,
    *,
    root: Path | None = None,
    given: Given = NOTHING_GIVEN,
    company: str | None = None,
) -> Table:
    """The one table of `path` (`read_tables`). E808 when its sheets cover different periods."""
    first, *others = read_tables(path, kind, profile, root=root, given=given, company=company)
    if others:
        listed = ", ".join(f"{t.start} to {t.end}" for t in (first, *others))
        raise SourcePeriodInvalid(f"{path.name}: its sheets cover different periods ({listed})")
    return first


def read_tables(
    path: Path,
    kind: str,
    profile: Choice = None,
    *,
    root: Path | None = None,
    given: Given = NOTHING_GIVEN,
    company: str | None = None,
) -> Iterator[Table]:
    """The rows of `path` read with the profile chosen (a name or a draft), or the best of the
    kind's confirmed and shipped profiles (`root`: the data folder; None: shipped only): one table
    for each period its sheets cover, oldest first, and for each GST return it holds. `company`:
    named in E807's command. E101/E102 (unreadable), E107, E807, E808."""
    tried = candidates(root, kind, profile)
    book = open_workbook(path, data_only=True)
    hits = returns(book, tried) if kind == "gst" else [h for h in [best(book, tried)] if h]
    if not hits:
        raise no_profile(path, kind, tried, shown(book), company)
    read = {sheet.title for _, found in hits for sheet, _ in found}
    left = _left(book, read)
    for hit in hits:
        yield from _tables(path, book, hit, (given, company), left)
        left = []


def returns(book: Workbook, profiles: list[Profile]) -> list[tuple[Profile, Found]]:
    """The GST returns a workbook holds, each with one profile: the one that reads the most of its
    sheets, then the best fit. A sheet whose title or lines name a return is read as that one."""
    read: dict[str, dict[str, tuple[Profile, Found]]] = {}
    for sheet in book.worksheets:
        said = return_named(sheet)
        hits = [
            (p, found)
            for p in profiles
            if said in (None, p.gst_return) and (found := _found_on(sheet, p))
        ]
        if not hits:
            continue
        its = max(hits, key=lambda hit: fit(hit[1], hit[0]))[0].gst_return
        by_profile = read.setdefault(its, {})
        for profile, found in hits:
            if profile.gst_return == its:
                by_profile.setdefault(profile.name, (profile, []))[1].extend(found)
    return [
        max(read[r].values(), key=lambda hit: (len(hit[1]), fit(hit[1], hit[0])))
        for r in GST_RETURNS
        if r in read
    ]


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


def _periods(
    path: Path, book: Workbook, profile: Profile, headers: Found, as_on: date | None = None
) -> dict[str, tuple[date, date]]:
    """sheet -> the period (start, end) its header lines state, else the one a sheet without the
    table states (the GST portal's "Read me"), else the date the user gave. E808 when none does; a
    bank sheet that states none is of the last period the others state; empty when none does."""
    tables = {sheet.title for sheet, _ in headers}
    cover = [
        " ".join(cell_text(v) for v in row if v is not None)
        for s in book.worksheets
        if s.title not in tables
        for row in s.iter_rows(max_row=SEARCH_ROWS, values_only=True)
    ]
    out = {}
    unsaid = []
    for sheet, (first, _) in headers:
        lines = _lines(sheet, first, profile)
        period = period_in(lines, profile) or period_in(cover, profile)
        if period is None and as_on is not None:
            period = as_on, as_on
        if period is not None:
            out[sheet.title] = period
        elif profile.kind != "bank":
            raise SourcePeriodInvalid(
                f"{path.name} sheet {sheet.title!r}: no header line above the column header gives "
                f"the period covered or its date (profile {profile.name}). Ask the user the date "
                "it is as on (the last day of its period) and load it again with --as-on "
                "YYYY-MM-DD"
            )
        else:
            unsaid.append(sheet.title)
    if out:
        out |= dict.fromkeys(unsaid, max(out.values()))
    return out


def read_period(path: Path, profile: Profile) -> tuple[date, date] | None:
    """The period `path` states, read with `profile` as `read_table` reads it, without its rows
    or unit (a folder check shows the period before the user is asked the unit): the first to the
    last of its sheets' (of a payroll workbook the last); None for a bank statement that states
    none. E807, E808."""
    book = open_workbook(path, data_only=True)
    hit = best(book, [profile])
    if hit is None:
        raise no_profile(path, profile.kind, [profile], "", None)
    found = sorted(_periods(path, book, profile, hit[1]).values())
    if not found or profile.kind == "payroll":
        return found[-1] if found else None
    return found[0][0], max(end for _, end in found)


def _row_dates(path: Path, rows: list[SheetRow], profile: Profile) -> tuple[date, date]:
    """The first and last date of a bank statement's lines. E808 when it has none."""
    days = [d for r in rows if (d := parse_date(r.cells.get("date"), profile)) is not None]
    if not days:
        raise SourcePeriodInvalid(
            f"{path.name}: no header line gives the period covered and no line has a date in the "
            f"profile's format ({profile.formats}, profile {profile.name})"
        )
    return min(days), max(days)


def _tables(
    path: Path,
    book: Workbook,
    hit: tuple[Profile, Found],
    told: tuple[Given, str | None],
    left: list[str],
) -> Iterator[Table]:
    """A table for each period of the sheets found; the last month alone of a payroll workbook with
    a sheet a month, and the months of a GST return together."""
    profile, headers = hit
    periods = _periods(path, book, profile, headers, told[0].as_on)
    spans = sorted(set(periods.values()))
    said = []
    as_on = told[0].as_on
    if as_on is not None and as_on not in {end for _, end in spans}:
        said.append(f"--as-on {as_on} is not used: the file gives its own period")
    if profile.kind == "payroll" and len(spans) > 1:
        others = ", ".join(name for name, period in periods.items() if period != spans[-1])
        said.append(
            f"the last month is loaded as the snapshot ({spans[-1][1]}); earlier sheets not "
            f"loaded: {others}"
        )
        spans = spans[-1:]
    if profile.kind == "gst" and spans:
        whole = spans[0][0], max(end for _, end in spans)
        periods, spans = dict.fromkeys(periods, whole), [whole]
    for span in spans or [None]:
        its = [h for h in headers if periods.get(h[0].title) == span]
        yield _table(path, (profile, its), told, span, said + left)
        left = []


def _table(
    path: Path,
    hit: tuple[Profile, Found],
    told: tuple[Given, str | None],
    span: tuple[date, date] | None,
    left: list[str],
) -> Table:
    (profile, headers), (given, company), said = hit, told, []
    rows = [r for sheet, (first, cols) in headers for r in _rows(sheet, first, cols, profile)]
    if span is None:
        span = _row_dates(path, rows, profile)
        said.append("no header line states the period: it is the first and last line's date")
    above = {sheet.title: _lines(sheet, first, profile) for sheet, (first, _) in headers}
    lines = tuple(t for texts in above.values() for t in texts)
    rupees, unit_from = resolve_unit(lines, profile, given.unit, path, company)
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
        (*said, *columns_said(profile, printed), *left),
    )

"""The tables of an Excel sheet and what their headers say (see `fin.extract.excel`): the title
above the header, the header row, and per value column its period, its length and its scope."""

import calendar
import re
from collections.abc import Container, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from fin.audit.errors import PeriodsNotDetected
from fin.extract.periods import MONTHS, NUMBERS, PHRASE, column_periods, months_in
from fin.extract.units import parse_figure, unit_in
from fin.periods import Calendar, Period

NOTES = "notes"

_PREFIX = re.compile(
    r"^(?:(?:as\s+(?:at|on)|(?:for\s+the\s+)?(?:(?:financial\s+)?year|period|quarter"
    r"|half[\s-]*year|(?:\d{1,2}|" + "|".join(NUMBERS) + r")\s+months?)\s+(?:ended|ending)"
    r"(?:\s+on)?|ytd|year\s+to\s+date)\s+)?"
)
_DATES = (
    (re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})$"), "dmy"),
    (re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[\s.,-]+([a-z]{3,9})[\s.,'-]+(\d{4}|\d{2})$"), "dmy"),
    (re.compile(r"^([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$"), "mdy"),
)
_MONTH = re.compile(r"^([a-z]{3,9})[\s.,'-]+(\d{4}|\d{2})$")
_YEAR = re.compile(r"^(?:f\.?\s*y\.?|financial\s+year)[\s:-]*'?(\d{4}|\d{2})$")
_YEARS = re.compile(
    r"^(?:(?:for\s+the\s+)?(?:f\.?\s*y\.?|financial\s+year|year)[\s:-]*)?(\d{4})\s*[-–/]\s*"
    r"(\d{4}|\d{2})$"
)
_STATUS_WORD = r"(?:(?:un-?\s?)?audited|reviewed|re-?stated|provisional)"
_STATUS = re.compile(
    rf"\s*[(\[]\s*{_STATUS_WORD}(?:\s*(?:,|&|and)\s*{_STATUS_WORD})?\s*[)\]]$|[\s*#^@]+$"
    rf"|(?<=\d)\s+{_STATUS_WORD}$"
)
_RESTATED = re.compile(r"^re-?stated\s+")
_MONEY = re.compile(r"[\s,(\[]+(?:amounts?\s*)?[(\[]?\s*(?:in\s+)?(?:₹|rs\b|inr\b|rupees\b)")
_MONEY_WORDS = frozenset(
    {"amount", "amounts", "in", "rs", "inr", "rupees", "hundred", "hundreds", "thousand",
     "thousands", "000", "000s", "lakh", "lakhs", "lac", "lacs", "crore", "crores", "cr", "crs",
     "million", "millions", "mn"}
)  # fmt: skip
_STATEMENTS = (
    ("cash_flow", re.compile(r"cash\s*flow|\bcf\b")),
    ("balance_sheet", re.compile(r"balance\s*sheet|\bbs\b")),
    ("profit_and_loss", re.compile(r"profit|\bp\s*[&/]?\s*l\b|\bloss\b|income\s+statement")),
)
_TITLES = (
    ("cash_flow", re.compile(r"cash\s*flow\s+statement|statement\s+of\s+cash\s*flow")),
    ("balance_sheet", re.compile(r"balance\s*sheet")),
    ("profit_and_loss", re.compile(r"profit\s*(?:and|&|or)\s*loss|income\s+statement")),
)
_NOTES_SHEET = re.compile(r"^notes?\b")
_NOTES_TITLE = re.compile(
    r"^notes?\s+(?:to|forming|on|annexed)\b|^notes?\s*(?:no\.?\s*)?[-:]?\s*\d"
)
_CONTINUED = re.compile(r"\bcont(?:inued|d)?\b")
_SCOPE_WORD = re.compile(r"\b(standalone|conso(?:l(?:idated)?)?)\b")
_MONTHLY = re.compile(r"\bmonthly\b|\bmonth\s+(?:of|ended|ending)\b")
_DATED = re.compile(
    r"\b(?:19|20)\d{2}\b|\bfy\s*'?\d{2}\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-' ]\d{2}\b"
)
APRIL_TO_MARCH = Calendar(4, [])


@dataclass
class Table:
    """One statement of a sheet: the texts above its header (from row `top`), the header row with
    the period end each value column names, the last row of its body, and the statement its title
    names (`NOTES` for notes, None when it names none)."""

    title: list[str]
    top: int
    row: int
    last: int
    periods: dict[int, date]
    statement: str | None
    sheet_title: list[str]


@dataclass(frozen=True)
class Column:
    period: Period
    end: date
    scope: str | None


@dataclass(frozen=True)
class _Line:
    """A row with no figure: its texts, and the period ends its cells name."""

    row: int
    texts: list[str]
    periods: dict[int, date]


def text_of(value: Any) -> str:
    """A header cell's text: lower case, spaces collapsed, a trailing "(Unaudited)" / "(Audited)"
    / "(Reviewed)" / "(Restated)" / "(Provisional)" or asterisk removed; '' for a blank or
    non-text cell."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.lower().split())
    while (bare := _STATUS.sub("", text)) != text:
        text = bare
    return text


def _year_named(text: str, cal: Calendar) -> date | None:
    """The end of the financial year a header names ("FY25", "2024-25", "F.Y. 2024-25")."""
    years = _YEARS.match(text)
    if years is not None:
        start, end = int(years.group(1)), int(years.group(2))
        if end % 100 != (start + 1) % 100:
            return None
    else:
        year = _YEAR.match(text)
        if year is None:
            return None
        end = int(year.group(1))
    named = cal.by_label.get(f"FY{end % 100:02d}")
    return named.end if named else None


def _date_in(value: Any, cal: Calendar = APRIL_TO_MARCH) -> date | None:
    """The date a header cell holds or names, if any: a month's last day for "Mar-25"."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _RESTATED.sub("", text_of(value))
    money = _MONEY.search(text)
    if money and _MONEY_WORDS.issuperset(re.findall(r"[a-z0-9]+", text[money.start() :])):
        text = text_of(text[: money.start()])
    named = _year_named(text, cal)
    return named if named is not None else _day_in(_PREFIX.sub("", text, count=1))


def _day_in(text: str) -> date | None:
    month = _MONTH.match(text)
    if month is not None and month.group(1) in MONTHS:
        year, number = _full_year(month.group(2)), MONTHS[month.group(1)]
        return date(year, number, calendar.monthrange(year, number)[1])
    for pattern, order in _DATES:
        match = pattern.match(text)
        if match is None:
            continue
        a, b, c = match.groups()
        day, month_name = (a, b) if order == "dmy" else (b, a)
        number = int(month_name) if month_name.isdigit() else MONTHS.get(month_name, 0)
        try:
            return date(_full_year(c), number, int(day))
        except ValueError:
            return None
    return None


def _full_year(digits: str) -> int:
    return int(digits) + 2000 if len(digits) == 2 else int(digits)


def parse_period(value: Any, cal: Calendar = APRIL_TO_MARCH) -> date | None:
    """The period end a header cell names, or None if it is not a period header. A period ends on
    a month's last day (as on the PDF path): any other date is not a period header."""
    found = _date_in(value, cal)
    if found is None or found.day != calendar.monthrange(found.year, found.month)[1]:
        return None
    return found


def header_value(cell: Any) -> Any:
    """A header cell's value; the last day of the month for a date Excel shows as a month only
    ("Mar-25", stored as 1 March)."""
    value = cell.value
    if not isinstance(value, datetime) or value.day != 1:
        return value
    shown = re.sub(r"\[[^\]]*\]|\"[^\"]*\"", "", cell.number_format).lower()
    if "d" in shown or "mmm" not in shown:
        return value
    return value.replace(day=calendar.monthrange(value.year, value.month)[1])


def is_dated(value: Any, cal: Calendar) -> bool:
    """Whether a header cell names a date or a year, period end or not."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 1900 <= value <= 2100
    return _date_in(value, cal) is not None or bool(_DATED.search(text_of(value)))


def is_figure(value: Any) -> bool:
    """Whether a cell holds a figure: a number, or text printed as one ("1,234.50", "-")."""
    if isinstance(value, str):
        return parse_figure(value) is not None
    return isinstance(value, int | float) and not isinstance(value, bool)


def no_saved_value(cell: Any, formulas: Worksheet) -> bool:
    """Whether a cell is a formula with no saved value."""
    if cell.value is not None:
        return False
    return str(formulas.cell(cell.row, cell.column).value).startswith("=")


def statement_in(text: str) -> str | None:
    """The statement a sheet holds, from its name and title rows (lower case)."""
    return next((s for s, pattern in _STATEMENTS if pattern.search(text)), None)


def _of_sheet(title: list[str]) -> str | None:
    """The statement a sheet's title names; NOTES when the sheet's name, or a title cell above
    any that names a statement, says it holds notes."""
    texts = [t.strip().lower() for t in title]
    if _NOTES_SHEET.match(texts[0]):
        return NOTES
    first = next((t for t in texts if _NOTES_TITLE.match(t) or statement_in(t)), "")
    return NOTES if _NOTES_TITLE.match(first) else statement_in(" ".join(texts))


def _titled(text: str) -> str | None:
    """The statement (or NOTES) a cell between two tables of a sheet is the title of."""
    text = text.strip().lower()
    if _NOTES_TITLE.match(text):
        return NOTES
    return next((s for s, pattern in _TITLES if pattern.search(text)), None)


def tables(sheet: Worksheet, formulas: Worksheet, cal: Calendar) -> tuple[list[Table], list[str]]:
    """The sheet's tables, top to bottom, and the texts above its first figures. A table's header is
    the row naming the most periods above its first figures (the last of equals), so a title
    row "As at 31 March 2025" is not one."""
    rows = list(sheet.iter_rows())
    figures = {
        c.column for r in rows for c in r if is_figure(c.value) or no_saved_value(c, formulas)
    }
    found: list[Table] = []
    lines: list[_Line] = []
    first = len(rows)
    for n, row in enumerate(rows, start=1):
        periods = _periods_in(row, figures, cal)
        columns = {c for line in lines for c in line.periods}
        columns |= set(found[-1].periods) if found else set()
        cells = [c for c in row if not columns or c.column in columns]
        if periods or not any(is_figure(c.value) or no_saved_value(c, formulas) for c in cells):
            lines.append(_Line(n, _texts([row]), periods))
            continue
        first = min(first, n - 1)
        _add_table(found, sheet.title, rows, lines)
        lines = []
    if not found:
        _add_table(found, sheet.title, rows, lines)
    return found, [sheet.title, *_texts(rows[:first])]


def _texts(rows: Iterable[Iterable[Any]]) -> list[str]:
    return [str(c.value) for row in rows for c in row if c.value is not None]


def _periods_in(
    row: Iterable[Any], figures: Container[int | None], cal: Calendar
) -> dict[int, date]:
    """The row's period cells by column. A row's first cell over a column without figures is a
    title, not a header."""
    filled = [c for c in row if c.value is not None]
    if filled and filled[0].column not in figures:
        filled = filled[1:]
    ends = ((c.column, parse_period(header_value(c), cal)) for c in filled)
    return {column: end for column, end in ends if end is not None}


def _add_table(found: list[Table], name: str, rows: list[Any], lines: list[_Line]) -> None:
    """Add the table whose header is in `lines` (the rows without figures above a figure row). After
    the first table, a repeated header with no title of its own goes on with the table above."""
    headers = [line for line in lines if line.periods]
    if not headers:
        return
    header = max(headers, key=lambda line: (len(line.periods), line.row))
    if not found:
        title = [name, *_texts(rows[: header.row - 1])]
        statement = _of_sheet(title)
        found.append(Table(title, 1, header.row, len(rows), header.periods, statement, title))
        return
    above, before = [line for line in lines if line.row < header.row], found[-1]
    named = next(((s, line) for line in reversed(above) if (s := _named(line))), None)
    texts = [text for line in above for text in line.texts]
    if named is None or _CONTINUED.search(" ".join(texts).lower()):
        same = all(before.periods.get(c) == end for c, end in header.periods.items())
        if same or len(header.periods) < len(before.periods):
            return
    statement, top = (named[0], named[1].row) if named else (None, header.row)
    before.last = top - 1
    found.append(
        Table(texts, top, header.row, len(rows), header.periods, statement, found[0].title)
    )


def _named(line: _Line) -> str | None:
    return next((s for text in reversed(line.texts) if (s := _titled(text))), None)


def _value_at(sheet: Worksheet, row: int, column: int) -> Any:
    """A cell's value; a merged cell's value in every cell it spans."""
    for span in sheet.merged_cells.ranges:
        if span.min_row <= row <= span.max_row and span.min_col <= column <= span.max_col:
            return sheet.cell(span.min_row, span.min_col).value
    return sheet.cell(row, column).value


def _is_heading(text: str) -> bool:
    """Whether a header cell names a period length or exactly one scope."""
    return _length_named(text) is not None or len(_scopes_in(text)) == 1


def _headings(sheet: Worksheet, table: Table, column: int) -> list[str]:
    """A value column's header texts, nearest first: its period cell, then each cell above it. A
    blank cell above the header takes the heading left of it in its row (a group heading typed
    once, over the value columns, not merged)."""
    first = min(table.periods)
    texts = [text_of(_value_at(sheet, table.row, column))]
    for row in range(table.row - 1, table.top - 1, -1):
        text = text_of(_value_at(sheet, row, column))
        if not text and column > first:
            left = next(
                (
                    t
                    for c in range(column - 1, first - 1, -1)
                    if (t := text_of(sheet.cell(row, c).value))
                ),
                "",
            )
            text = left if _is_heading(left) else ""
        texts.append(text)
    return [t for t in texts if t]


def _length_named(text: str) -> int | None:
    """The period length a heading names: a period cell ("Quarter ended 31.12.2025") or a cell
    that only names a length ("Six months ended"). Titles are not headings."""
    if parse_period(text) is not None or PHRASE.match(text):
        return months_in(text)
    return None


def _scopes_in(text: str) -> set[str]:
    return {
        "standalone" if word == "standalone" else "consolidated"
        for word in _SCOPE_WORD.findall(text)
    }


def _scope_of(headings: list[str]) -> str | None:
    """The scope the nearest heading naming exactly one gives ("Standalone", "Consolidated")."""
    named = (_scopes_in(text) for text in headings)
    return next((next(iter(scopes)) for scopes in named if len(scopes) == 1), None)


def columns_of(
    sheet: Worksheet, table: Table, cal: Calendar, default_scope: str, where: str
) -> dict[int, Column]:
    """Per value column, its period and scope. Raises E202 when a flow column names no length on a
    sheet of months or with quarter, half-year or nine-month columns, a column has no scope
    heading on a sheet that names both scopes, a period cannot be told, or two columns hold the
    same period and scope: fin never adds columns."""
    title = " ".join(table.title).lower()
    headings = {c: _headings(sheet, table, c) for c in table.periods}
    lengths = _lengths(headings, table, title, cal, where)
    scopes = {c: _scope_of(h) for c, h in headings.items()}
    unscoped = [c for c, scope in scopes.items() if scope is None]
    named = _scopes_in(title) | {s for s in scopes.values() if s}
    if unscoped and len(named) > 1:
        raise PeriodsNotDetected(
            f"{where} column {get_column_letter(unscoped[0])}: no 'Standalone' or "
            "'Consolidated' heading above it, and the sheet names both"
        )
    named = named or _scopes_in(" ".join(table.sheet_title).lower())
    fallback = next(iter(named), None) if len(named) == 1 else None
    dated = list(table.periods.items())
    periods = column_periods(
        cal, str(table.statement), [(end, lengths[c]) for c, end in dated], where=where
    )
    columns = {
        c: Column(period, end, scopes[c] or fallback)
        for (c, end), period in zip(dated, periods, strict=True)
    }
    _one_column_each(columns, default_scope, where)
    return columns


def _lengths(
    headings: dict[int, list[str]], table: Table, title: str, cal: Calendar, where: str
) -> dict[int, int | None]:
    """Per value column, the period length the nearest heading naming one gives."""
    lengths = {
        c: next((m for t in texts if (m := _length_named(t)) is not None), None)
        for c, texts in headings.items()
    }
    unnamed = [
        c
        for c, months in lengths.items()
        if months is None and not (headings[c] and _year_named(headings[c][0], cal))
    ]
    text = " ".join([title, *(t for texts in headings.values() for t in texts)])
    months = _MONTHLY.search(text) is not None
    if unnamed and table.statement != "balance_sheet" and (months or months_in(text) in (3, 6, 9)):
        raise PeriodsNotDetected(
            f"{where} column {get_column_letter(unnamed[0])}: no heading says whether it is a "
            f"{'month, ' if months else ''}quarter, half year, nine months or year, and the sheet "
            f"has {'monthly' if months else 'interim'} columns"
        )
    return lengths


def _one_column_each(columns: dict[int, Column], default_scope: str, where: str) -> None:
    held: dict[tuple[str, str], list[str]] = {}
    for c, column in columns.items():
        key = (column.period.label, column.scope or default_scope)
        held.setdefault(key, []).append(get_column_letter(c))
    for (period, scope), letters in held.items():
        if len(letters) > 1:
            raise PeriodsNotDetected(
                f"{where}: columns {', '.join(letters)} all give {period} {scope} (companies or "
                "units, budget against actual, or two sides of one statement side by side); fin "
                "does not add or choose between them"
            )


def unread_columns(
    sheet: Worksheet, table: Table, cal: Calendar
) -> list[tuple[str, str, int, bool]]:
    """(column letter, what its header is, how many figures, whether it is dated) of each column
    with figures under a header that names a date that is not a period end, or right of the first
    period column under no header of its own."""
    found = []
    for cell in next(sheet.iter_rows(min_row=table.row, max_row=table.row)):
        column = cell.column
        if column is None or column in table.periods:
            continue
        dated = is_dated(cell.value, cal)
        if not dated and (column < min(table.periods) or _has_name(sheet, table, column)):
            continue
        below = sheet.iter_rows(
            min_row=table.row + 1, max_row=table.last, min_col=column, max_col=column
        )
        figures = sum(1 for (c,) in below if is_figure(c.value))
        if figures:
            found.append((get_column_letter(column), str(cell.value), figures, dated))
    return found


def _has_name(sheet: Worksheet, table: Table, column: int) -> bool:
    """Whether a column has a header of its own in the header row or the row above it (a merged
    period cell, a unit line, a period length or a scope is not one)."""
    for row in (table.row, table.row - 1):
        value = sheet.cell(row, column).value if row else None
        text = text_of(value)
        if value is not None and unit_in(text) is None and not (text and _is_heading(text)):
            return True
    return False

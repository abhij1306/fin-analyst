"""The tables of an Excel sheet and what their headers say (see `fin.extract.excel`): the title
above the header, the header row, and per value column its period, its length and its scope."""

import re
from collections.abc import Container, Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from fin.audit.errors import PeriodsNotDetected
from fin.extract.excel_periods import (
    header_value,
    is_dated,
    parse_period,
    period_text,
    span_named,
    text_of,
    year_named,
)
from fin.extract.periods import PHRASE, column_periods, months_in
from fin.extract.units import parse_figure, unit_in
from fin.map.normalize import normalize_label
from fin.periods import Calendar, Period

NOTES = "notes"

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
_BEFORE_TITLE = re.compile(
    r"^(?:(?:the|standalone|consolidated|audited|unaudited|provisional|abridged)\s+)+"
)
_TITLE_START = re.compile(r"statement\s+of|balance\s*sheet|cash\s*flow|profit|income\s+statement")
_NUMBERED = re.compile(r"^\d{1,2}[a-z]?\s*[.):-]?\s+[a-z]")
_POLICIES = re.compile(r"\bsignificant accounting policies\b")
_STILL_FACE = re.compile(
    r"\bearnings?\b|\bcomprehensive\b|attributable|reclassified|discontinu|\btax\b"
)
_RESULTS = (
    re.compile(r"^(?:net )?(?:profit|loss|surplus|deficit)\b.*\b(?:year|period|after tax)"),
    re.compile(r"\bper (?:equity )?share\b"),
    re.compile(r"^total comprehensive"),
)
_CASH_END = re.compile(r"\bclosing\b|\b(?:end|close) of\b")
_BODY = {
    "balance_sheet": re.compile(r"^(?:equity and liabilities|assets|sources of funds)$", re.M),
    "profit_and_loss": re.compile(
        r"^(?:revenue|(?:net )?sales|turnover)\b.*^other income", re.M | re.S
    ),
}
_CONTINUED = re.compile(r"\bcont(?:inued|d)?\b")
_SCOPE_WORD = re.compile(r"\b(standalone|conso(?:l(?:idated)?)?)\b")
_MONTHLY = re.compile(r"\bmonthly\b|\bmonth\s+(?:of|ended|ending)\b")


@dataclass
class Table:
    """One statement of a sheet: the texts above its header (from row `top`), the header row with
    the period end each value column names, the last row of its body, and the statement its title
    names (`NOTES` for notes, None when it names none). `above`: the rows with figures above the
    sheet's first header, which no header covers. No `periods`: a titled header that names none."""

    title: list[str]
    top: int
    row: int
    last: int
    periods: dict[int, date]
    statement: str | None
    sheet_title: list[str]
    above: list[int] = field(default_factory=list)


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


def is_figure(value: Any) -> bool:
    """Whether a cell holds a figure: a number, or text printed as one ("1,234.50", "-")."""
    if isinstance(value, str):
        return parse_figure(value) is not None
    return isinstance(value, int | float) and not isinstance(value, bool)


def label_of(row: tuple[Any, ...], first_value_column: int) -> str:
    """A row's label: the first text cell left of the value columns that is more than numbering
    ("(a)", "I."), else the first text cell, or ''."""
    texts = [
        c.value.strip()
        for c in row[: first_value_column - 1]
        if isinstance(c.value, str) and c.value.strip()
    ]
    return next((t for t in texts if not _is_numbering(t)), texts[0] if texts else "")


def _is_numbering(text: str) -> bool:
    return normalize_label(f"{text} x") == "x" or not re.search(r"[^\W\d_]{2}", text)


def no_saved_value(cell: Any, formulas: Worksheet) -> bool:
    """Whether a cell is a formula with no saved value."""
    if cell.value is not None:
        return False
    return str(formulas.cell(cell.row, cell.column).value).startswith("=")


def holds_figure(cell: Any, formulas: Worksheet) -> bool:
    """Whether a cell holds a figure, or a formula that would give one."""
    return is_figure(cell.value) or no_saved_value(cell, formulas)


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


def _cells_below(row: Iterable[Any], found: list[Table], lines: list[_Line]) -> list[Any]:
    """The row's cells in the period columns named so far; all of them when none is named."""
    columns = {c for line in lines for c in line.periods}
    if found:
        columns |= set(found[-1].periods)
    return [c for c in row if not columns or c.column in columns]


def tables(sheet: Worksheet, formulas: Worksheet, cal: Calendar) -> tuple[list[Table], list[str]]:
    """The sheet's tables, top to bottom, and the texts above its first figures. A table's header is
    the row naming the most periods above its first figures (the last of equals), so a title
    row "As at 31 March 2025" is not one."""
    rows = list(sheet.iter_rows())
    figures = {c.column for r in rows for c in r if holds_figure(c, formulas)}
    found: list[Table] = []
    lines: list[_Line] = []
    uncovered: list[int] = []
    face = _Face("")
    first = len(rows)
    for n, row in enumerate(rows, start=1):
        periods = _periods_in(row, figures, cal)
        cells = _cells_below(row, found, lines)
        if periods or not any(holds_figure(c, formulas) for c in cells):
            line = _Line(n, _texts([row]), periods)
            if found and not periods and face.notes_begin(" ".join(line.texts[:2])):
                found[-1].last = n - 1
                found.append(Table(line.texts, n, n, len(rows), {}, NOTES, found[0].title))
                lines = []
                face = _Face(NOTES)
            lines.append(line)
            continue
        first = min(first, n - 1)
        tables_before = len(found)
        _add_table(found, sheet.title, rows, lines)
        lines = []
        if not found:
            uncovered.append(n)
        elif len(found) > tables_before:
            face = _Face(found[-1].statement)
        if found:
            face.add(
                label_of(row, min(found[-1].periods, default=len(row))),
                [c.value for c in cells if is_figure(c.value)],
            )
    if not found:
        _add_table(found, sheet.title, rows, lines)
    if found:
        found[0].above = [n for n in uncovered if _in_columns(rows[n - 1], found[0].periods)]
    return found, [sheet.title, *_texts(rows[:first])]


class _Face:
    """What was read of one statement, to tell where its notes begin under it on the same sheet: a
    figureless line, once the statement's last line was read, that is numbered ("3. Share
    capital"), is titled as notes or policies, or repeats a line of the statement."""

    def __init__(self, statement: str | None) -> None:
        self.statement = statement
        self.lines: set[str] = set()
        self.totals: list[list[Any]] = []
        self.complete = False

    def add(self, text: str, figures: list[Any]) -> None:
        label = normalize_label(text)
        self.lines.add(label)
        if self.statement == "profit_and_loss":
            self.complete |= any(result.search(label) for result in _RESULTS)
        elif self.statement == "cash_flow":
            self.complete |= _CASH_END.search(label) is not None
        elif self.statement == "balance_sheet" and label.startswith("total"):
            both = self.names("asset") and self.names("liabilit")
            self.complete |= (figures in self.totals and both) or (
                label == "total assets" and self.names("liabilit", "equity")
            )
            self.totals.append(figures)

    def names(self, *words: str) -> bool:
        return any(all(word in line for word in words) for line in self.lines)

    def notes_begin(self, text: str) -> bool:
        text = " ".join(text.lower().split())
        label = normalize_label(text)
        if not self.complete:
            return False
        if _NOTES_TITLE.match(text) or _POLICIES.search(text):
            return True
        note = _NUMBERED.match(text) is not None or label in self.lines
        return note and _STILL_FACE.search(label) is None


def _in_columns(row: Iterable[Any], periods: dict[int, date]) -> bool:
    """Whether a row has a label and a figure in one of the columns."""
    cells = list(row)
    return any(c.column in periods and is_figure(c.value) for c in cells) and any(
        isinstance(c.value, str) and not is_figure(c.value) and c.column < min(periods)
        for c in cells
    )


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


def _first_table(name: str, rows: list[Any], header: _Line) -> Table:
    """The sheet's first table: its title is every text above the header."""
    title = [name, *_texts(rows[: header.row - 1])]
    statement = _of_sheet(title)
    if len({s for t in title for s, pattern in _STATEMENTS if pattern.search(t.lower())}) > 1:
        statement = _of_body(rows[header.row :]) or statement
    return Table(title, 1, header.row, len(rows), header.periods, statement, title)


def _title_among(above: list[_Line], before: Table) -> tuple[str, _Line] | None:
    """The nearest line above a header that names a statement, with the statement. Under notes it
    must start as a title does."""
    named = next(((s, line) for line in reversed(above) if (s := _named(line))), None)
    if before.statement == NOTES and named is not None and not _is_title(named[1]):
        return None
    return named


def _add_table(found: list[Table], name: str, rows: list[Any], lines: list[_Line]) -> None:
    """Add the table whose header is in `lines` (the rows without figures above a figure row). After
    the first table, a repeated header with no title of its own goes on with the table above."""
    headers = [line for line in lines if line.periods]
    if not headers:
        _add_undated(found, lines, len(rows))
        return
    header = max(headers, key=lambda line: (len(line.periods), line.row))
    if not found:
        found.append(_first_table(name, rows, header))
        return
    above, before = [line for line in lines if line.row < header.row], found[-1]
    named = _title_among(above, before)
    texts = [text for line in above for text in line.texts]
    body = None if found[0].statement == NOTES else _of_body(rows[header.row :])
    read = {table.statement for table in found}
    if (named is None or named[0] == NOTES) and body and body not in read:
        named = (body, header)
    if named is None and before.statement == NOTES:
        return
    if named is None or _CONTINUED.search(" ".join(texts).lower()):
        same = all(before.periods.get(c) == end for c, end in header.periods.items())
        if same or len(header.periods) < len(before.periods):
            return
    statement, top = (named[0], named[1].row) if named else (None, header.row)
    before.last = top - 1
    found.append(
        Table(texts, top, header.row, len(rows), header.periods, statement, found[0].title)
    )


def _add_undated(found: list[Table], lines: list[_Line], last: int) -> None:
    """Add the table of a statement title over a "Particulars" header that names no period."""
    if not found:
        return
    for line in lines:
        statement = _named(line)
        header = next((x for x in lines if x.row > line.row and _is_header(x)), None)
        if header and statement not in (None, NOTES, found[-1].statement) and _is_title(line):
            found[-1].last = line.row - 1
            title = [text for x in lines if x.row >= line.row for text in x.texts]
            found.append(Table(title, line.row, header.row, last, {}, statement, found[0].title))
            return


def _is_header(line: _Line) -> bool:
    return any(text_of(text) == "particulars" for text in line.texts)


def _is_title(line: _Line) -> bool:
    """Whether a line starts as a statement's title does (a policy that names one does not)."""
    return any(_TITLE_START.match(_BEFORE_TITLE.sub("", text_of(text))) for text in line.texts)


def _of_body(rows: list[Any]) -> str | None:
    """The statement the first lines under a header are of."""
    lines = "\n".join(normalize_label(" ".join(_texts([row])[:1])) for row in rows[:6])
    return next((s for s, pattern in _BODY.items() if pattern.search(lines)), None)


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
    """The period length a heading names: a period cell ("Quarter ended 31.12.2025"), a span
    ("Apr-Sep 2025") or a cell that only names a length ("Six months ended"). Titles are not
    headings."""
    text = period_text(text)
    span = span_named(text)
    if span is not None:
        return span[1]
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
        if months is None and not (headings[c] and year_named(headings[c][0], cal))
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


def has_figures(sheet: Worksheet, table: Table) -> bool:
    rows = sheet.iter_rows(min_row=table.top, max_row=table.last)
    return any(is_figure(c.value) for row in rows for c in row)


def figures_above(table: Table, where: str) -> PeriodsNotDetected:
    """The error of the rows of figures above the sheet's first header with a period."""
    rows = table.above
    return PeriodsNotDetected(
        f"{where} rows {rows[0]} to {rows[-1]}: {len(rows)} rows of figures above the first "
        "header that names a period; they were not read"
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

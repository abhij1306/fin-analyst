"""What a file no column profile reads shows of itself (E807): its title and column header lines,
never a data row. `widest_text_row` is also the header row of a plain table with a title above it
(`fin.plain.read`)."""

import re
from collections.abc import Iterable
from datetime import date
from itertools import takewhile
from typing import Any

from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.extract.units import parse_figure

SEARCH_ROWS = 60
SHOWN_ROWS = 12
LINE_CELLS = 5
DATE_TEXT = re.compile(r"\d{1,4}[-/. ]\w{1,9}[-/. ]\d{2,4}")
Row = tuple[int, list[Any]]


def is_data(value: Any) -> bool:
    """A number, a date, or a figure or date written as text: a cell only data rows hold."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int | float | date):
        return True
    text = str(value).strip()
    return parse_figure(text) is not None or DATE_TEXT.fullmatch(text) is not None


def _filled(cells: Iterable[Any]) -> list[Any]:
    return [v for v in cells if v is not None and str(v).strip()]


def widest_text_row(rows: Iterable[Row]) -> int | None:
    """The number of the row with the most filled cells, each a text with a letter in it (the
    first of the widest), or None: the column header of an export with title lines above it."""
    best: tuple[int, int | None] = (1, None)
    for number, cells in rows:
        values = _filled(cells)
        named = all(not is_data(v) and any(c.isalpha() for c in str(v)) for v in values)
        if named and len(values) > best[0]:
            best = (len(values), number)
    return best[1]


def _line(number: int, values: list[Any]) -> str:
    return f"row {number}: " + " | ".join(" ".join(str(v).split()) for v in values)


def _is_line(values: list[Any]) -> bool:
    """Whether a row reads as a line of data: LINE_CELLS filled cells or more, one of them a figure
    or a date (a title line with a date has fewer cells)."""
    return len(values) >= LINE_CELLS and any(is_data(v) for v in values)


def top_rows(sheet: Worksheet) -> list[str]:
    """The title and column header lines: the rows above the first row holding a number, a date or
    a figure, ending before a one-cell row below a wider one (a ledger block's heading), and the
    widest row of names above the first line of data (the column header when title lines hold a
    date): a line of data is never printed, as it may hold a name."""
    rows = [
        (n, list(cells))
        for n, cells in enumerate(sheet.iter_rows(max_row=SEARCH_ROWS, values_only=True), start=1)
    ]
    lines: dict[int, str] = {}
    widest = 0
    for number, cells in rows:
        values = _filled(cells)
        if any(is_data(v) for v in values) or (len(values) == 1 and widest > 1):
            break
        widest = max(widest, len(values))
        if values:
            lines[number] = _line(number, values)
    lines = dict(list(lines.items())[:SHOWN_ROWS])
    header = widest_text_row(takewhile(lambda r: not _is_line(_filled(r[1])), rows))
    if header is not None:
        lines[header] = _line(header, _filled(rows[header - 1][1]))
    return list(lines.values())


def shown(book: Workbook) -> str:
    """`top_rows` of every sheet, as E807 prints them."""
    return "; ".join(f"sheet {s.title!r}: " + " / ".join(top_rows(s)) for s in book.worksheets)

"""Reading a file as plain tables (`fin.plain.load`): each sheet of a workbook (.xlsx, .xlsm, .xls)
or a CSV file that holds any cell is one table. Its first non-blank row is the header or, when that
is a one-cell title above a table, the widest row of names in the first rows
(`fin.extract.shown.widest_text_row`). Every later non-blank row is a data row, kept with its sheet
row (`source_row`). Nothing filed is lost:

- the title lines above the header are kept as text (`table_sheets.above`); with more than
  TITLE_ROWS of them the sheet is not one table under a title (notes to accounts) and is stored
  whole, as text in the columns `a`, `b`, `c` ... of the sheet;
- a row labelled Total or Grand Total at the foot is left out of the rows, so a sum over the table
  does not count it twice, and is kept as text (`table_sheets.totals`);
- a Word or PowerPoint file (.docx, .pptx) is one table of its paragraphs (`fin.plain.words`).

A column's type comes from its values: all true/false is BOOLEAN, all whole numbers BIGINT, all
numbers DECIMAL with the most decimals any value has (each value exactly as stored), all dates DATE,
dates with times TIMESTAMP; anything else, or a mix, is VARCHAR with each value as text. A CSV
holds text only; `fin.extract.text_table` says what is read as a number or a date."""

import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

from fin.audit.errors import FileUnreadable, ParseError
from fin.extract.quick import open_values
from fin.extract.shown import SEARCH_ROWS, widest_text_row
from fin.extract.text_table import read_rows
from fin.plain.words import TEXT_SUFFIXES, paragraphs

WORKBOOK = (".xlsx", ".xlsm", ".xls")
SUFFIXES = (*WORKBOOK, ".csv", *TEXT_SUFFIXES)
ROW = "source_row"
TITLE_ROWS = 15
FOOT_ROWS = 5
TOTAL = re.compile(r"(grand )?totals?\W*", re.I)
MAX_NAME = 60
MAX_SCALE = 18
BIGINT = 2**63
_NOT_WORD = re.compile(r"[^0-9a-z]+")

Mask = Callable[[str], str]


@dataclass(frozen=True)
class Column:
    name: str
    header: str
    type: str


@dataclass(frozen=True)
class Sheet:
    """One table: its sheet (None for a CSV), header row (0: none, stored whole), columns and data
    rows (sheet row, values in column order); `above` and `totals`: the filled rows kept out of
    them, as text."""

    sheet: str | None
    header_row: int
    columns: list[Column]
    rows: list[tuple[int, list[Any]]]
    above: tuple[str, ...] = ()
    totals: tuple[str, ...] = ()


def identifier(text: str, fallback: str) -> str:
    """`text` as a lower-case SQL name of letters, digits and _, at most MAX_NAME long; a name
    that does not start with a letter gets `fallback` in front."""
    word = _NOT_WORD.sub("_", text.casefold()).strip("_")[:MAX_NAME].strip("_")
    if not word:
        return fallback
    return word if word[0].isalpha() else f"{fallback}_{word}"[:MAX_NAME]


def unique(name: str, taken: set[str]) -> str:
    """`name`, or `name_2`, `name_3` ... when it is taken; added to `taken`."""
    found, n = name, 1
    while found in taken:
        n += 1
        found = f"{name[: MAX_NAME - len(str(n)) - 1]}_{n}"
    taken.add(found)
    return found


def text_of(value: Any) -> str:
    """A cell as text: a whole number as digits, a date in ISO form, anything else as written."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)


def _cell(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split()) or None
    return value


def _scale(value: Decimal) -> int:
    exponent = value.normalize().as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    return Decimal(str(value)) if isinstance(value, float) else Decimal(value)


def _numeric_type(values: list[Any]) -> str | None:
    numbers = [_number(v) for v in values]
    if any(n is None or not n.is_finite() for n in numbers):
        return None
    exact = [n for n in numbers if n is not None]
    scale = max(_scale(n) for n in exact)
    if scale == 0 and all(-BIGINT <= n < BIGINT for n in exact):
        return "BIGINT"
    digits = max(len(n.normalize().as_tuple().digits) for n in exact)
    if scale > MAX_SCALE or digits - min(digits, scale) + scale > 38:
        return None
    return f"DECIMAL(38, {scale})"


def column_type(values: list[Any]) -> str:
    """The SQL type of a column with these non-blank values (none: VARCHAR)."""
    if not values:
        return "VARCHAR"
    if all(isinstance(v, bool) for v in values):
        return "BOOLEAN"
    if all(isinstance(v, datetime | date) for v in values):
        timed = [v for v in values if isinstance(v, datetime)]
        return "TIMESTAMP" if any(v.time() != time() for v in timed) else "DATE"
    return _numeric_type(values) or "VARCHAR"


def typed(value: Any, sql_type: str) -> Any:
    """A value as its column's type stores it."""
    if value is None:
        return None
    if sql_type == "VARCHAR":
        return text_of(value)
    if sql_type == "DATE" and isinstance(value, datetime):
        return value.date()
    if sql_type.startswith(("DECIMAL", "BIGINT")):
        return _number(value)
    return value


def _header_at(filled: list[tuple[int, list[Any]]]) -> int:
    """The index of the header row of `filled` (the module docstring)."""
    if sum(c is not None for c in filled[0][1]) > 1:
        return 0
    found = widest_text_row(filled[:SEARCH_ROWS])
    return next((i for i, (n, _) in enumerate(filled) if n == found), 0)


def _line(number: int, cells: list[Any]) -> str:
    return f"row {number}: " + " | ".join(text_of(c) for c in cells if c is not None)


def _is_total(cells: list[Any]) -> bool:
    """A row whose first filled cell is Total or Grand Total, with a figure in another."""
    first, *rest = [c for c in cells if c is not None]
    return (
        isinstance(first, str)
        and TOTAL.fullmatch(first) is not None
        and any(_number(c) is not None for c in rest)
    )


def _table(sheet: str | None, grid: Iterable[tuple[int, list[Any]]]) -> Sheet | None:
    """The table in a sheet's rows (row number, cells), or None when every cell is blank."""
    filled = [(n, cells) for n, cells in grid if any(c is not None for c in cells)]
    if not filled:
        return None
    start = _header_at(filled)
    whole = start > TITLE_ROWS
    (header_row, header), body = (
        ((0, []), filled) if whole else (filled[start], filled[start + 1 :])
    )
    above = () if whole else tuple(_line(*row) for row in filled[:start])
    foot = [] if whole else [row for row in body[-FOOT_ROWS:] if _is_total(row[1])]
    if foot and len(foot) < len(body):
        out = {n for n, _ in foot}
        body = [row for row in body if row[0] not in out]
    else:
        foot = []
    width = max(len(cells) for _, cells in filled)
    used = [
        i
        for i in range(width)
        if any(i < len(cells) and cells[i] is not None for _, cells in filled)
    ]
    taken = {ROW}
    columns = []
    for i in used:
        head = text_of(header[i]) if i < len(header) and header[i] is not None else ""
        letter = get_column_letter(i + 1).lower() if sheet is not None else i + 1
        values = [cells[i] for _, cells in body if i < len(cells) and cells[i] is not None]
        name = str(letter) if whole else identifier(head, f"column_{letter}")
        columns.append(
            Column(unique(name, taken), head, "VARCHAR" if whole else column_type(values))
        )
    pairs = list(zip(used, columns, strict=True))
    rows = [
        (n, [typed(cells[i] if i < len(cells) else None, c.type) for i, c in pairs])
        for n, cells in body
    ]
    return Sheet(sheet, header_row, columns, rows, above, tuple(_line(*row) for row in foot))


def _masked(value: Any, mask: Mask) -> Any:
    if value is None or isinstance(value, bool | datetime | date | time):
        return value
    text = text_of(value)
    found = mask(text)
    return value if found == text else found


def _workbook(path: Path, mask: Mask, sheets: Collection[str] | None) -> list[Sheet]:
    found = []
    with open_values(path) as book:
        for title, rows in book:
            if sheets is not None and title not in sheets:
                continue
            grid = ((n, [_masked(_cell(v), mask) for v in row]) for n, row in enumerate(rows, 1))
            table = _table(title, grid)
            if table is not None:
                found.append(table)
    return found


def _csv(path: Path, mask: Mask) -> list[Sheet]:
    grid = ((n, [_masked(c, mask) for c in cells]) for n, cells in enumerate(read_rows(path), 1))
    table = _table(None, grid)
    return [] if table is None else [table]


def _words(path: Path, mask: Mask) -> list[Sheet]:
    said = [(n, [part, mask(text)]) for n, (part, text) in enumerate(paragraphs(path), 1)]
    columns = [Column("slide", "", "BIGINT"), Column("text", "", "VARCHAR")]
    return [Sheet(None, 0, columns, said)] if said else []


def read_tables(path: Path, mask: Mask, sheets: Collection[str] | None = None) -> list[Sheet]:
    """The tables of `path` (only of these `sheets` of a workbook), each text cell and header passed
    through `mask` (a value fin masks elsewhere becomes its token). E101 for a file of another type,
    E102 for a protected workbook, E204 when no sheet of the file holds a cell."""
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise FileUnreadable(
            f"{path.name}: a plain table loads from {', '.join(SUFFIXES)} files only"
        )
    if suffix in TEXT_SUFFIXES:
        tables = _words(path, mask)
    else:
        tables = _csv(path, mask) if suffix == ".csv" else _workbook(path, mask, sheets)
    if not tables and sheets is None:
        raise ParseError(f"{path.name}: no sheet holds any cell; nothing loaded")
    return tables

"""Reading a file as plain tables (`fin ingest --kind table`): each sheet of a workbook (.xlsx,
.xlsm, .xls) or a CSV file that holds any cell is one table. Its first non-blank row is the header;
every later non-blank row is a data row, kept with its sheet row (`source_row`). Nothing is guessed
beyond that: no title lines, units, periods or totals are read.

A column's type comes from its values: all true/false is BOOLEAN, all whole numbers BIGINT, all
numbers DECIMAL with the most decimals any value has (each value exactly as stored), all dates DATE,
dates with times TIMESTAMP; anything else, or a mix, is VARCHAR with each value as text. A CSV
holds text only: a cell that is a plain integer (no leading zero), a plain decimal (digits, a
point, digits) or a date written YYYY-MM-DD is read as that, anything else stays text."""

import csv
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

from fin.audit.errors import FileUnreadable, ParseError
from fin.extract.excel import open_workbook

WORKBOOK = (".xlsx", ".xlsm", ".xls")
SUFFIXES = (*WORKBOOK, ".csv")
ROW = "source_row"
MAX_NAME = 60
MAX_SCALE = 18
BIGINT = 2**63
_INTEGER = re.compile(r"-?(?:0|[1-9]\d*)")
_DECIMAL = re.compile(r"-?\d+\.\d+")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_NOT_WORD = re.compile(r"[^0-9a-z]+")

Mask = Callable[[str], str]


@dataclass(frozen=True)
class Column:
    name: str
    header: str
    type: str


@dataclass(frozen=True)
class Sheet:
    """One table: its sheet (None for a CSV), header row, columns and data rows (sheet row,
    values in column order)."""

    sheet: str | None
    header_row: int
    columns: list[Column]
    rows: list[tuple[int, list[Any]]]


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


def _csv_value(text: str) -> Any:
    text = text.strip()
    if not text:
        return None
    if _INTEGER.fullmatch(text):
        return int(text)
    if _DECIMAL.fullmatch(text):
        return Decimal(text)
    if _ISO_DATE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return text
    return text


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


def _table(sheet: str | None, grid: Iterable[tuple[int, list[Any]]]) -> Sheet | None:
    """The table in a sheet's rows (row number, cells), or None when every cell is blank."""
    filled = [(n, cells) for n, cells in grid if any(c is not None for c in cells)]
    if not filled:
        return None
    (header_row, header), body = filled[0], filled[1:]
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
        fallback = f"column_{get_column_letter(i + 1).lower() if sheet is not None else i + 1}"
        values = [cells[i] for _, cells in body if i < len(cells) and cells[i] is not None]
        name = unique(identifier(head, fallback), taken)
        columns.append(Column(name, head, column_type(values)))
    pairs = list(zip(used, columns, strict=True))
    rows = [
        (n, [typed(cells[i] if i < len(cells) else None, c.type) for i, c in pairs])
        for n, cells in body
    ]
    return Sheet(sheet, header_row, columns, rows)


def _masked(value: Any, mask: Mask) -> Any:
    if value is None or isinstance(value, bool | datetime | date | time):
        return value
    text = text_of(value)
    found = mask(text)
    return value if found == text else found


def _workbook(path: Path, mask: Mask) -> list[Sheet]:
    book = open_workbook(path, data_only=True)
    found = []
    for ws in book.worksheets:
        grid = (
            (n, [_masked(_cell(v), mask) for v in row])
            for n, row in enumerate(ws.iter_rows(values_only=True), start=1)
        )
        table = _table(ws.title, grid)
        if table is not None:
            found.append(table)
    return found


def _csv(path: Path, mask: Mask) -> list[Sheet]:
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            records = list(csv.reader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise FileUnreadable(f"{path.name}: not a readable UTF-8 CSV file ({exc})") from exc
    grid = (
        (n, [_masked(_csv_value(c), mask) for c in cells]) for n, cells in enumerate(records, 1)
    )
    table = _table(None, grid)
    return [] if table is None else [table]


def read_tables(path: Path, mask: Mask) -> list[Sheet]:
    """The tables of `path`, each text cell and header passed through `mask` (a value fin masks
    elsewhere becomes its token). E101 for a file that is not a workbook or CSV, E102 for a
    protected workbook, E204 when no sheet holds a cell."""
    suffix = path.suffix.lower()
    if suffix not in SUFFIXES:
        raise FileUnreadable(
            f"{path.name}: a plain table loads from {', '.join(SUFFIXES)} files only"
        )
    tables = _csv(path, mask) if suffix == ".csv" else _workbook(path, mask)
    if not tables:
        raise ParseError(f"{path.name}: no sheet holds any cell; nothing loaded")
    return tables

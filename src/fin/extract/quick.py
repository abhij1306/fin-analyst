"""Reading a large workbook only as far as a question needs.

- `head_of`: a copy of a large .xlsx with only the first HEAD_ROWS rows of each sheet. What kind of
  file it is shows there (its titles, its column header, its first rows), and opening every row of a
  register to look at its header takes openpyxl 200 times longer.
- `open_values`: each sheet's rows as values, one at a time, with none of the cells' formats."""

import re
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fin.extract.workbook import open_workbook

HEAD_ROWS = 400
LARGE = 200_000
"""A smaller workbook opens at once: it is read as it is."""
_SHEET = re.compile(r"xl/worksheets/[^/]+\.xml")
_ROW = re.compile(rb"<(?:\w+:)?row[ >]")
_END = re.compile(rb"</(?:\w+:)?sheetData>")


def head_of(path: Path, folder: Path) -> Path:
    """`path`, or for a large .xlsx its head, written to `folder` under the same name. A file that
    is not a workbook is returned as it is: opening it says why."""
    if path.suffix.lower() not in (".xlsx", ".xlsm") or path.stat().st_size < LARGE:
        return path
    target = folder / path.name
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as head:
            for entry in source.infolist():
                cut = _SHEET.fullmatch(entry.filename) is not None
                head.writestr(entry.filename, _top(source, entry) if cut else source.read(entry))
    except (zipfile.BadZipFile, RuntimeError, OSError):
        return path
    return target


def _top(source: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    """The sheet's XML without the rows after HEAD_ROWS; what follows the rows (merged ranges)
    stays."""
    data = source.read(entry)
    for count, row in enumerate(_ROW.finditer(data)):
        if count == HEAD_ROWS:
            end = next(_END.finditer(data, max(data.rfind(b"sheetData>") - 32, 0)), None)
            return data if end is None else data[: row.start()] + data[end.start() :]
    return data


@contextmanager
def open_values(path: Path) -> Iterator[Iterable[tuple[str, Iterable[tuple[Any, ...]]]]]:
    """(title, rows) of each sheet, read as they are asked for. E101, E102."""
    streamed = path.suffix.lower() in (".xlsx", ".xlsm")
    book = open_workbook(path, data_only=True, read_only=streamed)
    try:
        for sheet in book.worksheets if streamed else ():
            sheet.reset_dimensions()  # type: ignore[attr-defined]
        yield ((ws.title, ws.iter_rows(values_only=True)) for ws in book.worksheets)
    finally:
        book.close()


def sheet_names(path: Path) -> list[str]:
    """The names of a workbook's sheets. E101, E102."""
    with open_values(path) as book:
        return [title for title, _ in book]

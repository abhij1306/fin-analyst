"""Rows of a text table: a CSV file, or the tab-separated text some banks download as .xls. A cell
that is a plain integer (no leading zero), a plain decimal (digits, a point, digits) or a date
written YYYY-MM-DD is read as that; anything else stays text."""

import csv
import re
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.workbook.workbook import Workbook

from fin.audit.errors import FileUnreadable

_INTEGER = re.compile(r"-?(?:0|[1-9]\d*)")
_DECIMAL = re.compile(r"-?\d+\.\d+")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def is_text(path: Path) -> bool:
    """Whether a file named .xls is tab-separated text or a web page, not a workbook."""
    try:
        with path.open("rb") as handle:
            head = handle.read(1024)
    except OSError as exc:
        raise FileUnreadable(f"{path.name}: {exc}") from exc
    return b"\x00" not in head and (b"\t" in head or head.lstrip()[:1] == b"<")


def _value(text: str) -> Any:
    text = ILLEGAL_CHARACTERS_RE.sub("", text).strip()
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


def read_rows(path: Path) -> list[list[Any]]:
    """The rows of a UTF-8 text table, tab-separated when most of its lines have a tab.
    E101 when it is not one (an HTML page saved as .xls included)."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
        if text.lstrip().startswith("<"):
            raise FileUnreadable(
                f"{path.name}: a web page saved with a workbook's name. Open it in Excel, save it "
                "as .xlsx and load that"
            )
        lines = text.splitlines()
        tabbed = sum("\t" in line for line in lines) * 2 > len(lines)
        records = list(csv.reader(StringIO(text, newline=""), delimiter="\t" if tabbed else ","))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise FileUnreadable(f"{path.name}: not a readable UTF-8 CSV file ({exc})") from exc
    return [[_value(cell) for cell in cells] for cells in records]


def as_workbook(path: Path) -> Workbook:
    """The text table as a workbook with one sheet."""
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = "Sheet1"
    for cells in read_rows(path):
        sheet.append([float(v) if isinstance(v, Decimal) else v for v in cells])
    return book

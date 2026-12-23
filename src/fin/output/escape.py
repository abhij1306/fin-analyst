"""Escaping at output (docs/engineering.md rule 7): text from a document, the user or Claude
reaches Markdown, HTML and Excel only through these functions, one per target.
tests/unit/test_output.py fails when a module escapes on its own or saves a workbook without
`excel_book`."""

import html as _html
import re

from openpyxl.cell.cell import Cell
from openpyxl.workbook import Workbook


def html(text: object) -> str:
    """Text for HTML content or a quoted attribute: & < > " and ' escaped. None is empty."""
    return _html.escape("" if text is None else str(text), quote=True)


_MARKUP = re.compile(r"[\\`*\[\]<>~|]|(?<!\w)_|_(?!\w)|&(?=#?\w+;)")
_LINE_START = re.compile(r"^[ \t]*(?:([#+=-])(?=[\s#+=-]|$)|(\d+)([.)])(?=\s|$))?", re.MULTILINE)


def _first_mark(found: re.Match[str]) -> str:
    """A line's first mark (a heading, a list or a rule) escaped, its indent dropped."""
    mark, digits, dot = found.groups()
    return f"\\{mark}" if mark else f"{digits}\\{dot}" if digits else ""


def markdown_text(text: object) -> str:
    """Free text for a Markdown paragraph: every character Markdown or HTML would read as markup is
    escaped, so the text shows as it is written (`A*B*C`, `<script>`) and never becomes a tag, a
    link, a heading or a list. None is empty."""
    escaped = _MARKUP.sub(r"\\\g<0>", "" if text is None else str(text))
    return _LINE_START.sub(_first_mark, escaped)


def markdown_cell(text: object) -> str:
    """One Markdown table cell: on one line (a newline would end the row), markup and pipes
    escaped, so a cell cannot split. None is empty."""
    return _MARKUP.sub(r"\\\g<0>", " ".join(("" if text is None else str(text)).split()))


def excel_cell(cell: Cell) -> None:
    """Keep a cell's text as text. openpyxl stores a string that starts with "=" as a formula, so
    text from a document would run in Excel (formula injection); fin writes no formulas."""
    if cell.data_type == "f":
        cell.data_type = "s"


def excel_book(book: Workbook) -> Workbook:
    """Every cell of every sheet through `excel_cell`; call it just before saving a workbook."""
    for sheet in book.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell, Cell):
                    excel_cell(cell)
    return book

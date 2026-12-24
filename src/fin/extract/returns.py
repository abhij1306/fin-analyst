"""The GST return a sheet names ("GSTR-3B Summary", or a line above its table)."""

import re

from openpyxl.worksheet.worksheet import Worksheet

from fin.extract.source_period import cell_text

TITLE_ROWS = 4
TITLE_CELLS = 3
RETURN_NAME = re.compile(r"\bGSTR\s?-?\s?(1|3B|2B)\b", re.IGNORECASE)


def return_named(sheet: Worksheet) -> str | None:
    """'gstr1', 'gstr3b' or 'gstr2b', from the sheet's title or its first lines; a row of more
    than `TITLE_CELLS` filled cells is a column header ("GSTR-1 Period" of a GSTR-2B)."""
    rows = sheet.iter_rows(max_row=TITLE_ROWS, values_only=True)
    filled = ([cell_text(v) for v in row if v is not None] for row in rows)
    lines = (" ".join(cells) for cells in filled if len(cells) <= TITLE_CELLS)
    said = next((m for text in (sheet.title, *lines) if (m := RETURN_NAME.search(text))), None)
    return None if said is None else f"gstr{said[1].lower()}"

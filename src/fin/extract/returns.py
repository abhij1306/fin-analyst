"""The GST return a sheet names ("GSTR-3B Summary", or a line above its table)."""

import re

from openpyxl.worksheet.worksheet import Worksheet

from fin.extract.source_period import cell_text

TITLE_ROWS = 4
RETURN_NAME = re.compile(r"\bGSTR\s?-?\s?(1|3B|2B)\b", re.IGNORECASE)


def return_named(sheet: Worksheet) -> str | None:
    """'gstr1', 'gstr3b' or 'gstr2b', from the sheet's title or its first lines."""
    rows = sheet.iter_rows(max_row=TITLE_ROWS, values_only=True)
    lines = (" ".join(cell_text(v) for v in row if v is not None) for row in rows)
    said = next((m for text in (sheet.title, *lines) if (m := RETURN_NAME.search(text))), None)
    return None if said is None else f"gstr{said[1].lower()}"

"""Find a profile's column headers on a sheet: the row they start at and the column of each field
(`find_header`), and every header as printed with the field read from it (`header_texts`). A header
may take several rows and be merged over several columns."""

from collections.abc import Callable, Iterator
from typing import Any

from openpyxl.worksheet.worksheet import Worksheet

from fin.extract.profiles import Profile, norm
from fin.extract.shown import SEARCH_ROWS

Header = tuple[str, str | None]


Merged = dict[tuple[int, int], tuple[int, int]]


def _merged(sheet: Worksheet) -> Merged:
    """(row, column) -> the first cell of its merged range, for the ranges near the sheet's top."""
    filled = {}
    for span in sheet.merged_cells.ranges:
        if span.min_row > SEARCH_ROWS + 5:
            continue
        for row in range(span.min_row, span.max_row + 1):
            for column in range(span.min_col, span.max_col + 1):
                filled[(row, column)] = (span.min_row, span.min_col)
    return filled


def find_header(sheet: Worksheet, profile: Profile) -> tuple[int, dict[int, str]] | None:
    """(first data row, column -> field) where the headers of the profile's required fields are
    found (every mapped field when it names none), else None."""
    if not profile.columns:
        return None
    needed = profile.required or set(profile.columns.values())
    merged = _merged(sheet)
    width = min(sheet.max_column, 60)
    for top in range(1, min(sheet.max_row, SEARCH_ROWS) + 1):
        found = _columns_at(sheet, merged, top, profile, width)
        if needed <= set(found.values()):
            return top + profile.header_rows, found
    return None


def header_texts(sheet: Worksheet, first: int, profile: Profile) -> tuple[Header, ...]:
    """Each non-blank column header of the row above `first`: (text as printed, the field read
    from that column or None)."""
    merged = _merged(sheet)
    top = first - profile.header_rows
    read = _columns_at(sheet, merged, top, profile, min(sheet.max_column, 60))
    out: list[Header] = []
    for column in range(1, min(sheet.max_column, 60) + 1):
        text = _header_text(sheet, merged, top, column, profile.header_rows)
        if text:
            printed = _header_text(sheet, merged, top, column, profile.header_rows, _printed)
            left = out[-1] if out else None
            joined = _joined_to_left(merged, top, column, profile.header_rows)
            if not (joined and left == (printed, read.get(column))):
                out.append((printed, read.get(column)))
    return tuple(out)


def column_texts(sheet: Worksheet, last: int) -> Iterator[tuple[int, int, list[str]]]:
    """(top row, rows, the header text of each column as printed) of every place a header of one
    or two rows may be, to the row `last`."""
    merged, width = _merged(sheet), min(sheet.max_column, 60)
    for top in range(1, min(sheet.max_row, last) + 1):
        for rows in (1, 2):
            yield (
                top,
                rows,
                [
                    _header_text(sheet, merged, top, column, rows, _printed)
                    for column in range(1, width + 1)
                ],
            )


def _printed(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _header_text(
    sheet: Worksheet,
    merged: Merged,
    top: int,
    column: int,
    rows: int,
    clean: Callable[[Any], str] = norm,
) -> str:
    """The header text of a column over `rows` rows from `top`, repeated lines once."""
    parts: list[str] = []
    for row in range(top, top + rows):
        text = clean(sheet.cell(*merged.get((row, column), (row, column))).value)
        if text and (not parts or parts[-1] != text):
            parts.append(text)
    return " ".join(parts)


def _joined_to_left(merged: Merged, top: int, column: int, rows: int) -> bool:
    """The column's header is one merged cell with the column to its left."""
    return any(
        (at := merged.get((row, column))) is not None and at == merged.get((row, column - 1))
        for row in range(top, top + rows)
    )


def _columns_at(
    sheet: Worksheet, merged: Merged, top: int, profile: Profile, width: int
) -> dict[int, str]:
    """column -> field for the profile's headers found in the rows from `top`: the first column
    with the header, with the ones a merged header also covers (Tally's Particulars: "To", then
    the name). A bank's Dr/Cr column right of its balance is the balance's (`balance_dr_cr`)."""
    found: dict[int, str] = {}
    for column in range(1, width + 1):
        text = _header_text(sheet, merged, top, column, profile.header_rows)
        field = profile.columns.get(text)
        left = found.get(column - 1)
        if field is None:
            continue
        if field == "dr_cr" and left == "balance":
            found[column] = "balance_dr_cr"
        elif field not in found.values() or (
            left == field and _joined_to_left(merged, top, column, profile.header_rows)
        ):
            found[column] = field
    return found

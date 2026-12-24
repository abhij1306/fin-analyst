"""Query rows as a compact table for a chat: one header line, then a line per row with `|` between
the cells. An empty cell is a missing value. A column with one value in every row is said once above
the table, and one with no value at all is only named; the source columns of a row become one
`source` cell, with the files listed once below. `--json` keeps the exact values and names."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

PLACES = 6
REPEATED = 3
SOURCE = ("source_file", "source_ref", "source_confirmed", "source_read_by")

Row = dict[str, Any]


def number(value: Decimal | float) -> str:
    """A number without exponent or trailing zeros, to 6 decimals (6 digits for a smaller one)."""
    text = (
        f"{value:.{PLACES}f}" if abs(value) >= 10**-PLACES or not value else f"{value:.{PLACES}g}"
    )
    if "." in text and "e" not in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def cell(value: Any) -> str:
    """A value on one line; the time of a date at midnight is left out."""
    if value is None:
        return ""
    if isinstance(value, Decimal | float):
        return number(value)
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date().isoformat()
    if isinstance(value, list | tuple):
        return ",".join(map(cell, value))
    return " ".join(str(value).split()).replace("|", "\\|")


def _source(row: Row, files: dict[str, int]) -> str:
    """The row's source as `[file number] sheet!cell`, with what is unusual about it."""
    if row["source_file"] is None:
        return ""
    said = [f"[{files.setdefault(row['source_file'], len(files) + 1)}]", cell(row["source_ref"])]
    if row["source_confirmed"] is False:
        said.append("unconfirmed")
    if row["source_read_by"] not in (None, "fin"):
        said.append(f"read by {row['source_read_by']}")
    return " ".join(filter(None, said))


def table(rows: Sequence[Row]) -> tuple[list[str], list[str], list[str]]:
    """(what is said once and the header, a line per row, a line per source file)."""
    files: dict[str, int] = {}
    sourced = bool(rows) and all(name in rows[0] for name in SOURCE)
    source = "source"
    while sourced and source in rows[0]:
        source += "_cell"
    texts = []
    for row in rows:
        shown = {k: cell(v) for k, v in row.items() if not (sourced and k in SOURCE)}
        texts.append(shown | ({source: _source(row, files)} if sourced else {}))
    head, columns = _once(texts)
    body = [_joined([text[name] for name in columns]) for text in texts]
    return [*head, "|".join(columns)], body, [f"[{n}] {cell(name)}" for name, n in files.items()]


def _joined(cells: list[str]) -> str:
    """The cells of a row, without the empty ones at its end."""
    filled = max((n for n, text in enumerate(cells, start=1) if text), default=0)
    return "|".join(cells[:filled])


def _once(texts: list[dict[str, str]]) -> tuple[list[str], list[str]]:
    """What is said once instead of in every row, and the columns the table keeps."""
    names = list(texts[0]) if texts else []
    values = {name: {text[name] for text in texts} for name in names}
    if len(texts) < REPEATED or all(len(found) == 1 for found in values.values()):
        return [], names
    blank = [name for name in names if values[name] == {""}]
    same = [name for name in names if len(values[name]) == 1 and name not in blank]
    head = [f"every row: {'; '.join(f'{n} {texts[0][n]}' for n in same)}"] if same else []
    head += [f"no value in any row: {', '.join(blank)}"] if blank else []
    return head, [name for name in names if len(values[name]) > 1]

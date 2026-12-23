"""A typed source reference (`fin adjust propose --source`, `fin fdd finding ... --evidence`): is it
a loaded file, with the sheet and cell or row it names?

One of fin's own views (`revenue_split`) or reconciliations (`service_recast FY25`) counts too. A
part that is not one keeps the user's words with `TYPED` after them: nothing is refused, and what
rests on it says so.
"""

import re
from pathlib import Path

import duckdb

from fin.diligence.export_xlsx import loaded_files, parse_ref, workbook

TYPED = "(as typed, not checked)"
PAGE = re.compile(r"^p(?:age)?s?[. ]*\d", re.IGNORECASE)


def _found(root: Path, files: list[tuple[int, str, str, str, str]], part: str) -> bool:
    part = re.sub(r"^[^:/!]+: ", "", part)
    parsed = parse_ref(part, files, None)
    if parsed is None:
        return any(
            part == f[1] or (part.startswith(f[1] + " ") and PAGE.match(part[len(f[1]) + 1 :]))
            for f in files
        )
    file_id, sheet, cells = parsed
    name, archive = next((f[1], f[2]) for f in files if f[0] == file_id)
    book = workbook(root, name, archive)
    if book is None or sheet not in book.sheetnames:
        return False
    page = book[sheet]
    try:
        return all(
            int(c) <= page.max_row if c.isdigit() else page[c].value is not None for c in cells
        )
    except ValueError:
        return False


def checked(
    con: duckdb.DuckDBPyConnection, root: Path, engagement_id: int, text: str | None
) -> str | None:
    """The reference with `TYPED` after each part (split at '; ') that is not in a loaded file."""
    if not text:
        return text
    files = loaded_files(con, engagement_id)
    names = {
        n
        for (n,) in con.execute(
            "SELECT table_name FROM information_schema.tables UNION SELECT name FROM recon_runs"
        ).fetchall()
        if "_" in n
    }
    return "; ".join(
        part
        if part.endswith(TYPED) or part.split(" ")[0] in names or _found(root, files, part)
        else f"{part} {TYPED}"
        for part in text.split("; ")
    )

"""What fin could not read in a file it loads as filed: a cell that is not a number or a date, a row
with no key field, a date two formats read differently. The load never refuses such a file: the cell
is stored NULL (or the row left out when a field the table cannot be without is missing), and each
is noted here while the file is read. The load then records the notes as findings on the file
(check `not_read`, `fin.findings`), naming sheet and row and keeping the cells as filed, for the
user to accept or ask Claude to fix.

Parsers raise `Unreadable` for a cell; `keep_out` notes it and leaves the row out, `cell` notes it
and gives None. `note` records anything else (an ambiguous date, a unit that differs). Outside
`collecting` (a plan or preview that only reads the file) the notes are dropped. For a kind with
masked fields (`collecting(keep_cells=False)`: payroll, registers, order book, GST, bank) a note
keeps only where and why, never the cells: they would put names and account numbers in the
findings and the audit log unmasked.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

CHECK = "not_read"
_NOTES: ContextVar[list[dict[str, Any]] | None] = ContextVar("fin_unread", default=None)
_CELLS: ContextVar[bool] = ContextVar("fin_unread_cells", default=True)


class Unreadable(ValueError):
    """A cell or row fin cannot read as filed; its message says where and why."""


@contextmanager
def collecting(*, keep_cells: bool = True) -> Iterator[list[dict[str, Any]]]:
    """Collect the notes of the reads inside the block; `keep_cells` False keeps no cell text."""
    notes: list[dict[str, Any]] = []
    token, cells = _NOTES.set(notes), _CELLS.set(keep_cells)
    try:
        yield notes
    finally:
        _NOTES.reset(token)
        _CELLS.reset(cells)


def _printed(cells: Any) -> str | None:
    if cells is None:
        return None
    if isinstance(cells, dict):
        return "; ".join(f"{k}: {v}" for k, v in cells.items() if v is not None) or None
    return str(cells)


def note(where: str, finding: str, message: str, printed: Any = None) -> None:
    """Note one thing not read as filed at `where` ('Sheet!row'); `printed`: the cells as filed."""
    notes = _NOTES.get()
    if notes is not None:
        notes.append(
            {
                "finding": finding,
                "label": where,
                "fin_source": where,
                "fin_printed": _printed(printed) if _CELLS.get() else None,
                "message": message,
            }
        )


def left_out(sheet: str, row: int, why: str, cells: Any = None) -> None:
    """Note a row left out of its table, with its cells as filed."""
    note(f"{sheet}!{row}", "row_left_out", f"{why}; the row is not loaded", cells)


def no_rows(file_name: str, what: str) -> None:
    """Note a file loaded with none of its rows (`what`: the rows it should hold)."""
    note(file_name, "no_rows", f"{file_name}: no {what} fin can read below the column header")


@contextmanager
def keep_out(sheet: str, row: int, cells: Any = None) -> Iterator[None]:
    """Leave the row out when reading it raises `Unreadable`, and note it with its cells."""
    try:
        yield
    except Unreadable as exc:
        left_out(sheet, row, str(exc), cells)


def cell[T](read: Callable[[], T], where: str, value: Any) -> T | None:
    """`read()`, or None (stored NULL) and a note when the cell is unreadable."""
    try:
        return read()
    except Unreadable as exc:
        note(where, "cell_not_read", f"{exc}; stored as blank", value)
        return None

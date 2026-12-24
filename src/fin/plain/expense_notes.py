"""The lines of the notes "Other expenses" and "Finance costs" on a sheet kept as a plain table
(`fin.plain.load`), stored beside it in `expense_note_lines`: which of the two a cost is under in
each filed year decides whether EBITDA is on one basis (view `ebitda_basis_notes`). A note starts at
its heading, a row with no figure, and ends at its total or the next heading. The figures of a line
are taken in the order filed, the newest year first; no figure is used for a sum."""

import re
from typing import Any

from fin.plain.read import Sheet

_NUMBER = r"^(?:note\s*)?(?:no\.?\s*)?(?:\d+(?:\.\d+)*|\([a-z]\)|[a-z]\))?[\s.:)-]*"
HEADINGS = (
    (re.compile(_NUMBER + r"other expenses?\W*$", re.IGNORECASE), "other_expenses"),
    (
        re.compile(_NUMBER + r"finance (?:costs?|charges|expenses)\W*$", re.IGNORECASE),
        "finance_cost",
    ),
)
FIGURE = re.compile(r"\(?-?[\d,]*\.?\d+\)?")
END = re.compile(r"(?:sub[- ]?|grand )?totals?\b", re.IGNORECASE)


def _split(cells: list[Any]) -> tuple[str | None, list[str]]:
    """A row's first words and its figures as filed."""
    texts = [str(c).strip() for c in cells if c is not None]
    figures = [t for t in texts if FIGURE.fullmatch(t)]
    return next((t for t in texts if not FIGURE.fullmatch(t)), None), figures


def lines(table: Sheet) -> list[tuple[int, str, str, int, str]]:
    """(sheet row, account of the note, label, 1 for the newest year, the figure as filed)."""
    out: list[tuple[int, str, str, int, str]] = []
    account: str | None = None
    for number, cells in table.rows:
        label, figures = _split(cells)
        if label is None:
            continue
        if not figures:
            account = next((name for shape, name in HEADINGS if shape.match(label)), None)
        elif END.match(label):
            account = None
        elif account:
            out += [(number, account, label, n, text) for n, text in enumerate(figures, 1)]
    return out

"""The lines of the notes "Other expenses" and "Finance costs" on a sheet kept as a plain table
(`fin.plain.load`), stored beside it in `expense_note_lines`: which of the two a cost is under in
each filed year decides whether EBITDA is on one basis (view `ebitda_basis_notes`). A note starts at
its heading, a row with no figure, and ends at its total or the next heading: a numbered one, or any
where the note's own has no number. A subheading or a row of column names does not end it. The
columns with figures are the years as filed, the newest first; no figure is used for a sum."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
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


YEAR = re.compile(r"20\d\d")
NUMBERED = re.compile(r"(?:note\s*)?(?:no\.?\s*)?\d", re.IGNORECASE)
ABOVE = re.compile(r"row (\d+): (.*)", re.DOTALL)
Figures = dict[int, str]


@dataclass
class _Note:
    """The note being read: its account, whether its heading is numbered, and its lines (sheet row,
    label, figures by column)."""

    account: str
    numbered: bool
    lines: list[tuple[int, str, Figures]] = field(default_factory=list)


def _split(cells: list[Any]) -> tuple[str | None, bool, Figures, int]:
    """A row's first words, whether a number comes before or starts them, the figures after them by
    column as filed, and how many cells have words."""
    texts = {i: str(c).strip() for i, c in enumerate(cells) if c is not None}
    worded = [i for i, text in texts.items() if not FIGURE.fullmatch(text)]
    if not worded:
        return None, False, {}, 0
    first = worded[0]
    figures = {i: t for i, t in texts.items() if i > first and FIGURE.fullmatch(t)}
    numbered = min(texts) < first or NUMBERED.match(texts[first]) is not None
    return texts[first], numbered, figures, len(worded)


def _all_rows(table: Sheet) -> Iterator[tuple[int, list[Any]]]:
    """Every row above the total, the title lines and the header row first: a note's heading may be
    any of them."""
    for said in table.above:
        if found := ABOVE.fullmatch(said):
            yield int(found[1]), list(found[2].split(" | "))
    yield table.header_row, [column.header or None for column in table.columns]
    yield from table.rows


def _placed(note: _Note) -> Iterator[tuple[int, str, str, int, str]]:
    """The note's lines, each figure with the place of its column among those of the note."""
    columns = sorted({i for _, _, figures in note.lines for i in figures})
    for number, label, figures in note.lines:
        for i, text in figures.items():
            yield number, note.account, label, columns.index(i) + 1, text


def lines(table: Sheet) -> list[tuple[int, str, str, int, str]]:
    """(sheet row, account of the note, label, 1 for the newest year, the figure as filed)."""
    notes: list[_Note] = []
    note: _Note | None = None
    for number, cells in _all_rows(table):
        label, numbered, figures, worded = _split(cells)
        if label is None:
            continue
        account = next((name for shape, name in HEADINGS if shape.match(label)), None)
        if account and all(YEAR.fullmatch(text) for text in figures.values()):
            note = _Note(account, numbered)
            notes.append(note)
        elif note is None:
            continue
        elif figures and END.match(label):
            note = None
        elif figures:
            note.lines.append((number, label, figures))
        elif numbered or (worded == 1 and not note.numbered):
            note = None
    return [line for note in notes for line in _placed(note)]

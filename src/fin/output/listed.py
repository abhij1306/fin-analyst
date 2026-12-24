"""Lists sized for a chat: a command prints as many rows as fit ROOM characters, says how many
there are, and prints every row with its `--full` option (`FullOption`)."""

from collections.abc import Callable, Sequence
from typing import Annotated, Any

import typer

from fin.output.as_json import dumps, print_json

ROOM = 5_000
"""Characters of a list a command prints unless told `--full`: about 1,250 tokens."""

FullOption = Annotated[
    bool,
    typer.Option("--full", help="Print everything (default: the first that fit, and the counts)."),
]


def fitting(texts: Sequence[str], room: int | None = None) -> int:
    """How many of the texts, from the first, fit `room` (ROOM) characters (at least one)."""
    room = ROOM if room is None else room
    for count, text in enumerate(texts):
        room -= len(text) + 1
        if room < 0:
            return max(count, 1)
    return len(texts)


def cut_note(shown: int, total: int, rest: str = "`--full` prints every one") -> str:
    return f"showing {shown} of {total}: {rest}"


def cut(text: str, length: int) -> str:
    """The text, or its first `length` characters and `...`."""
    return text if len(text) <= length else f"{text[:length].rstrip()}..."


def few(names: Sequence[str], shown: int = 3) -> str:
    """The first names, then how many more there are."""
    more = len(names) - shown
    return ", ".join(names[:shown]) + (f" and {more} more" if more > 0 else "")


def slim(rows: Sequence[dict[str, Any]], *without: str) -> list[dict[str, Any]]:
    """The rows without their missing values and the columns `without`."""
    return [{k: v for k, v in row.items() if v is not None and k not in without} for row in rows]


def echo_rows(
    rows: list[dict[str, Any]],
    json_output: bool,
    line: Callable[[Any], str],
    empty: str,
    full: bool = True,
    room: int | None = None,
) -> None:
    """Print a list, a `line` per row (`empty` without one), or its rows as JSON. Without `full` a
    list that does not fit `room` (ROOM) is cut: the text ends with how many rows it shows
    of how many; the JSON is an object with row_count, shown, note and rows instead of the list."""
    texts = [dumps(row) for row in rows] if json_output else [line(row) for row in rows]
    shown = len(rows) if full else fitting(texts, room)
    note = cut_note(shown, len(rows)) if shown < len(rows) else None
    if not json_output:
        typer.echo("\n".join([*texts[:shown], *([note] if note else [])]) or empty)
    elif note is None:
        print_json(rows)
    else:
        print_json({"row_count": len(rows), "shown": shown, "note": note, "rows": rows[:shown]})


def echo_groups(
    groups: list[list[dict[str, Any]]], line: Callable[[list[dict[str, Any]]], str]
) -> None:
    """Print a `line` per group of rows, as many as fit ROOM, then how many rows they are."""
    texts = [line(rows) for rows in groups]
    shown = fitting(texts)
    if shown < len(texts):
        count = sum(len(rows) for rows in groups[:shown])
        texts[shown:] = [cut_note(count, sum(map(len, groups)))]
    typer.echo("\n".join(texts))


def capped(lists: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Several lists for one JSON object, each cut to what fits ROOM, with a note per cut list."""
    shown = {name: fitting([dumps(row) for row in rows]) for name, rows in lists.items()}
    notes = {
        name: cut_note(shown[name], len(rows))
        for name, rows in lists.items()
        if shown[name] < len(rows)
    }
    return {
        **{name: rows[: shown[name]] for name, rows in lists.items()},
        **({"notes": notes} if notes else {}),
    }


NAMED = 5
"""Items a decision names one by one; more are counted."""


def counted(lines: list[str], total: str) -> list[str]:
    """The lines of what was decided, or `total` when they are more than NAMED."""
    return lines if len(lines) <= NAMED else [total]


def brief(lines: list[str], rest: str) -> list[str]:
    """The lines that fit ROOM, then how many there are and where the rest is listed."""
    shown = fitting(lines)
    return lines if shown == len(lines) else [*lines[:shown], cut_note(shown, len(lines), rest)]

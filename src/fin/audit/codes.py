"""The meaning and the next step of every error code (SPEC-23 row 2), one source for the CLI, the
web UI and `fin error`: `codes.toml` beside this file. docs/errors.md shows the same table; a test
checks that the two agree and that every error class has its row.

A screen shows `screen_step`: the code's text under "On a screen" in errors.md, else its next step
when that names no command (a screen never does, docs/ui.md), else `ASK`.

A next step may name placeholders (`<company>`, `<file>`, `<kind>`, `<run_id>`...): `next_step`
fills those its values give and leaves the rest for the reader to fill."""

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from fin.audit.errors import ErrorCodeUnknown

PLACEHOLDER = re.compile(r"<([a-z_]+)>")
ALIASES = {"co": "company", "path": "file"}
NAMES_COMMAND = re.compile(r"`|(?<![\w-])--[a-z]")
ASK = "Ask the assistant in the chat what to do next: it knows this code's step."


@dataclass(frozen=True)
class Row:
    code: str
    meaning: str
    next: str
    screen: str | None = None


@cache
def rows() -> dict[str, Row]:
    """code -> its row; a row that covers several codes (E401-E405) is under each."""
    with (Path(__file__).with_name("codes.toml")).open("rb") as handle:
        data = tomllib.load(handle)
    return {
        code: Row(
            str(entry.get("row", code)),
            str(entry["meaning"]),
            str(entry["next"]),
            entry.get("screen"),
        )
        for code, entry in data.items()
    }


def row(code: str) -> Row:
    """The row of `code` (upper or lower case); E014 for a code fin does not have."""
    found = rows().get(code.strip().upper())
    if found is None:
        raise ErrorCodeUnknown(
            f"{code!r} is not an error code of fin; the codes are in docs/errors.md"
        ).with_context(code=code)
    return found


def fill(text: str, values: dict[str, Any]) -> str:
    """`text` with each placeholder its values give replaced (`<co>` and `<company>` by the
    company, `<file>` by the file's path)."""

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        found = values.get(name, values.get(ALIASES.get(name, "")))
        return match.group(0) if found in (None, "") else str(found)

    return PLACEHOLDER.sub(value, text)


def next_step(code: str | None, values: dict[str, Any] | None = None) -> str | None:
    """What to do after a failure with `code`, its placeholders filled from `values`; None for no
    code or a code with no row."""
    found = rows().get(code or "")
    return None if found is None else fill(found.next, values or {})


def screen_step(code: str | None, values: dict[str, Any] | None = None) -> str | None:
    """What a screen shows as the next step after a failure with `code`; None for no code or a code
    with no row."""
    found = rows().get(code or "")
    if found is None:
        return None
    text = found.screen or (ASK if NAMES_COMMAND.search(found.next) else found.next)
    return fill(text, values or {})

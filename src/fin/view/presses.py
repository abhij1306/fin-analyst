"""What a press on the deal page says: `<action>:<ids or gate>@<hash>[:<reason>]`, e.g.
`review-confirm-ledgers:1-40,52@9f2c01ab77de`. `hash` stands for the rows as the page showed them:
each row carries one of its cells and details (`row_hash`), and a press carries their sum
(`press_hash`; the page adds them up the same way), so a press on a row that changed since is told
apart. `described` reads a press against the page's data in words, for the hook that asks the user
(`.claude/hooks/gate_guard.py`), which is why this module imports nothing heavy."""

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, NamedTuple

from fin.audit.errors import ActionInvalid
from fin.paths import view_dir

ITEM = re.compile(r"(\d{1,9})(?:-(\d{1,9}))?", re.ASCII)
HASH = re.compile(r"[0-9a-f]{12}")
MODULUS = 1 << 48
MAX_IDS = 5000
DATA = "deal.json"
NAMED = 10
CELL = 60


class Press(NamedTuple):
    action: str
    items: list[str]
    hash: str
    reason: str


def row_hash(cells: list[str], detail: list[dict[str, Any]]) -> str:
    text = json.dumps([cells, detail], ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def press_hash(hashes: Iterable[str]) -> str:
    return f"{sum(int(h, 16) for h in hashes) % MODULUS:012x}"


def read(press: str) -> Press:
    """The parts of a press. E008 for a press without its hash or with an id that is not one."""
    action, _, rest = press.partition(":")
    item, _, reason = rest.partition(":")
    shown, _, seen = item.partition("@")
    if not HASH.fullmatch(seen):
        raise ActionInvalid(
            f"{press[:60]!r} is not a press of the deal page (<action>:<ids>@<hash>): run it as "
            "the page recorded it"
        )
    return Press(action, _items(shown), seen, reason.strip())


def _items(shown: str) -> list[str]:
    if shown.isalnum() and not shown.isdigit():
        return [shown.upper()]
    out: list[str] = []
    for part in shown.split(","):
        found = ITEM.fullmatch(part)
        last = int(found[2] or found[1]) if found else 0
        if not found or not 0 <= last - int(found[1]) < MAX_IDS:
            raise ActionInvalid(f"{shown[:60]!r} is not an item id")
        out += [str(i) for i in range(int(found[1]), last + 1)]
    if len(out) > MAX_IDS:
        raise ActionInvalid(f"{len(out)} items in one press; at most {MAX_IDS}")
    return list(dict.fromkeys(out))


def rows_of(tabs: Iterable[dict[str, Any]], action: str) -> dict[str, tuple[dict[str, Any], str]]:
    """The rows that offer `action`, by id, each with its grid's title."""
    return {
        row["id"]: (row, grid["title"])
        for tab in tabs
        for grid in tab["grids"]
        if any(a["name"] == action for a in grid["actions"])
        for row in grid["rows"]
        if row["id"] is not None
    }


def unchanged(press: Press, rows: dict[str, tuple[dict[str, Any], str]]) -> bool:
    """Whether every row of the press is there and reads as it did when it was pressed."""
    if not all(i in rows for i in press.items):
        return False
    return press_hash(rows[i][0]["hash"] for i in press.items) == press.hash


def described(root: Path, company: str, presses: list[str]) -> list[str]:
    """Each press in words, from the page's data: the action, and each row's cells (the first
    `NAMED`). A press the data does not match says so: `fin view apply` will refuse it."""
    path = view_dir(root, company) / DATA
    tabs = json.loads(path.read_text(encoding="utf-8"))["tabs"] if path.is_file() else []
    out = []
    for text in presses:
        try:
            press = read(text)
        except ActionInvalid as exc:
            out.append(f"the presses could not be read against the deal page: {exc}")
            continue
        rows = rows_of(tabs, press.action)
        if not unchanged(press, rows):
            out.append(f"{text}: changed since it was pressed, fin will refuse it")
            continue
        title = rows[press.items[0]][1]
        why = f", reason: {press.reason}" if press.reason else ""
        out.append(f"{press.action}: {len(press.items)} in {title}{why}")
        out += [
            "  " + " | ".join(c[:CELL] for c in rows[i][0]["cells"] if c)
            for i in press.items[:NAMED]
        ]
        if len(press.items) > NAMED:
            out.append(f"  and {len(press.items) - NAMED} more")
    return out

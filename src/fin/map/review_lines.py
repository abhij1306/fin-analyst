"""What `fin review list` prints: items with one proposal, confidence and reason are one line with
their ids as ranges, so the user can decide on them together (`fin review confirm <co> 3-40`). An
item alone in its proposal keeps its own line; `--full` prints every item."""

from collections.abc import Callable
from typing import Any

from fin.ids import spelled
from fin.output.listed import echo_groups, echo_rows
from fin.services.reviews import Kind

Row = dict[str, Any]
Text = Callable[[Row], str]
NAMES = 5
UNPROPOSED = 100


def _grouped(rows: list[Row], proposal: Text) -> list[list[Row]]:
    """The rows with the same proposal, confidence and reason together, in order of first id."""
    found: dict[tuple[Any, ...], list[Row]] = {}
    for row in rows:
        kept = (row.get("company"), row["status"], row.get("confidence"), row.get("reason"))
        found.setdefault((*kept, proposal(row)), []).append(row)
    return list(found.values())


def _proposed(row: Row, value: str) -> str:
    sure = "" if row.get("confidence") is None else f" (confidence {row['confidence']})"
    return f"-> {value}{sure}: {row.get('reason')}"


def _line(rows: list[Row], id_key: str, name: Text, said: str, names: int) -> str:
    """A group: its ids, how many, what is said of all of them and its first `names` names."""
    company = f"{rows[0]['company']} " if "company" in rows[0] else ""
    ids = spelled([row[id_key] for row in rows])
    more = f" and {len(rows) - names} more" if len(rows) > names else ""
    if more and names == UNPROPOSED:
        more += " (`--full`)"
    listed = ", ".join(repr(name(row)) for row in rows[:names])
    return f"{company}#{ids} ({len(rows)}) [{rows[0]['status']}] {said}: {listed}{more}"


def echo_kind(rows: list[Row], kind: Kind, json_output: bool, full: bool) -> None:
    """The rows of a review kind, grouped when the kind proposes a value for each item. Without a
    proposal the first UNPROPOSED names are printed: Claude needs each to propose one."""
    if json_output or full or not rows or kind.proposal is None:
        echo_rows(rows, json_output, kind.text, f"no {kind.title.lower()} waiting", full)
        return
    name, value = kind.columns[0].read, kind.columns[-1].read

    def line(group: list[Row]) -> str:
        if len(group) == 1:
            return kind.text(group[0])
        proposed = kind.proposed(group[0])
        said = _proposed(group[0], value(group[0])) if proposed else "no proposal"
        return _line(group, kind.id_key, name, said, NAMES if proposed else UNPROPOSED)

    echo_groups(_grouped(rows, value), line)


def echo_items(items: list[Row], text: Text, json_output: bool, full: bool) -> None:
    """The statement labels: a proposed new account alone, the others by account, and those with
    no proposal by statement and section."""
    if json_output or full or not items:
        echo_rows(items, json_output, text, "nothing to review", full)
        return

    def said(item: Row) -> str:
        if item.get("new_account"):
            return f"new account #{item['id']}"
        if item["account"]:
            return _proposed(item, f"{item['statement']} {item['account']}")
        return f"{item['statement']} / {item['section']!r}"

    def line(group: list[Row]) -> str:
        if len(group) == 1:
            return text(group[0])
        names = NAMES if group[0]["account"] else UNPROPOSED
        return _line(group, "id", lambda item: item["label"], said(group[0]), names)

    echo_groups(_grouped(items, said), line)

"""The information request list actions (SPEC-22 item 14): set an item's due date, mark
one received, record a file the company does not have and export the list. Each runs as an audited
run with its CLI command's name; the run's arguments record `via` and `actor`. fin sends
nothing."""

from pathlib import Path

from fin.audit.logger import Run
from fin.diligence import requests, unavailable
from fin.services.result import ActionResult, perform


def set_item(
    root: Path,
    company: str,
    item: str,
    due: str | None,
    received: bool | None,
    *,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin requests set`: the due date of one item, or that it was received (E884, E803)."""

    def body(run: Run) -> list[str]:
        row = requests.set_item(run, company, item, due, received, actor=actor)
        return [requests.format_item(row)]

    args = {"company": company, "item": item, "due": due, "received": received}
    args |= {"via": via, "actor": actor}
    return perform(root, "requests set", args, body)


def set_not_available(
    root: Path,
    company: str,
    kind: str,
    period: str,
    words: str | None,
    *,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin requests not-available`: record in the user's words that the company has no such file,
    or, with `words` None, withdraw it (E884, E803)."""

    def body(run: Run) -> list[str]:
        if words is None:
            return [unavailable.withdraw(run, company, kind, period, actor=actor)]
        return [unavailable.record(run, company, kind, period, words, actor=actor).text]

    args = {"company": company, "kind": kind, "period": period, "words": words}
    args |= {"withdraw": words is None, "via": via, "actor": actor}
    return perform(root, "requests not-available", args, body)


def export_requests(root: Path, company: str, *, via: str, actor: str) -> ActionResult:
    """`fin requests export`: the list as an Excel copy for the user to send; the line is its
    path."""

    def body(run: Run) -> list[str]:
        return [str(requests.export(run, company))]

    args = {"company": company, "via": via, "actor": actor}
    return perform(root, "requests export", args, body)

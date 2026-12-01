"""Saved checks on the Forensic and Differences screens (SPEC-23 row 5, `fin.checks`): the
company's checks and those for every company, the proposed ones with what they returned when the
assistant proposed them and Confirm and Reject, and the confirmed ones that run with the forensic
tests (a flag check) or the reconciliations (a compare check), with Withdraw. Confirm and Reject
pass actor `user` to `fin.checks.decide`, Withdraw to `fin.checks.withdraw`, as the CLI does;
nothing else changes a check here. The route is in
`fin.ui.checks_screen`; this module needs no web extra, so the screens' loaders import it."""

from pathlib import Path
from typing import Any

from fin.actor import USER
from fin.audit.errors import DatabaseLocked, FinError, UiActionInvalid
from fin.audit.logger import Run
from fin.checks import decide, list_checks, withdraw
from fin.services.result import ActionResult, perform
from fin.wording import on_screen

TARGETS = {"confirm": "confirmed", "reject": "rejected", "withdraw": "withdrawn"}


def checks_card(root: Path, company: str, form: str | None = None) -> dict[str, Any]:
    """The checks by status (only those of `form` when given), or the code and message when they
    cannot be read."""
    try:
        found = [c for c in list_checks(root, company) if form is None or c["form"] == form]
    except DatabaseLocked:
        raise
    except FinError as error:
        return {"problem": f"{error.code}: {on_screen(error.message)}"}
    return {s: [c for c in found if c["status"] == s] for s in ("proposed", "confirmed")}


def act(root: Path, company: str, op: str, name: str) -> ActionResult:
    """Confirm or reject one proposed check, or withdraw a confirmed one. E008 for another op or no
    name."""
    if op not in TARGETS:
        raise UiActionInvalid(f"unknown check action {op[:20]!r}; nothing changed")
    if not name.strip():
        raise UiActionInvalid("name the check; nothing changed")
    target = TARGETS[op]

    def body(run: Run) -> list[str]:
        if op == "withdraw":
            done = withdraw(run, company, name.strip(), actor=USER)
        else:
            done = decide(run, company, name.strip(), target, actor=USER)
        return [f"check {done['name']} {target}"]

    args = {"company": company, "name": name.strip(), "via": "ui"}
    return perform(root, f"check {op}", args, body)

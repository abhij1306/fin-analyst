"""The Playbook screen (System menu; SPEC-22 section 0): the entries in force for the company picked
(every company's before one is picked), the proposed ones with Confirm and Reject, the rules with
where each value came from, fin's settings beside them, and a form to add an entry. `POST /playbook`
changes it through `fin.services.playbook` with actor `user`, as the CLI does."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from fin.actor import USER
from fin.audit.errors import DatabaseLocked, FinError, UiActionInvalid
from fin.playbook.entries import NewEntry
from fin.playbook.rules import RULES
from fin.playbook.store import TOPICS
from fin.services import playbook as services
from fin.services.result import ActionResult, Refused
from fin.ui import screens
from fin.wording import on_screen

Known = Callable[[Path, str | None], str | None]
ENTRY_FIELDS = (
    "decision",
    "words",
    "topic",
    "scope",
    "rule",
    "value",
    "date",
    "source",
    "replaces",
)


def playbook_screen(root: Path, company: str | None) -> dict[str, Any]:
    """`fin playbook list` for the company, with the choices of the add form; the code and
    message when the playbook cannot be read."""
    choices = {"topics": TOPICS, "rule_names": list(RULES)}
    try:
        return services.show(root, company) | choices
    except DatabaseLocked:
        raise
    except FinError as error:
        return {"problem": f"{error.code}: {on_screen(error.message)}"} | choices


def _new_entry(form: dict[str, str]) -> NewEntry:
    given = {name: (form.get(name) or "").strip() for name in ENTRY_FIELDS}
    optional = ("rule", "value", "date", "source", "replaces")
    return NewEntry(
        decision=given["decision"],
        words=given["words"],
        topic=given["topic"],
        scope=given["scope"] or "all",
        **{name: given[name] or None for name in optional},
    )


def act(root: Path, form: dict[str, str]) -> ActionResult:
    """One change from the screen's forms (`op`: add, confirm, reject or withdraw). E008 for an
    unknown op or a missing entry id."""
    op, item = form.get("op", ""), (form.get("item") or "").strip()
    if op == "add":
        return services.add_entry(root, _new_entry(form), via="ui", actor=USER)
    if op not in ("confirm", "reject", "withdraw"):
        raise UiActionInvalid(f"unknown playbook action {op[:20]!r}; nothing changed")
    if not item:
        raise UiActionInvalid("name the entry; nothing changed")
    if op == "withdraw":
        words = form.get("words") or ""
        return services.withdraw_entry(root, item, words, via="ui", actor=USER)
    target = "confirmed" if op == "confirm" else "rejected"
    return services.decide_entries(root, [item], target, via="ui", actor=USER)


def add_playbook_routes(app: FastAPI, root: Path, templates: Jinja2Templates, known: Known) -> None:
    @app.post("/playbook", response_class=HTMLResponse)
    async def playbook_post(request: Request) -> HTMLResponse:
        """A change on the Playbook screen; the screen again with its outcome on top."""
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        company = known(root, form["company"]) if form.get("company") else None
        try:
            outcome = act(root, form)
        except UiActionInvalid as error:
            outcome = Refused.before_run(error)
        context = {
            "company": company,
            "tab_counts": screens.tab_counts(root, company),
            "data": playbook_screen(root, company),
            "screen": "playbook",
            "outcome": outcome,
        }
        return templates.TemplateResponse(request, "_acted.html", context)

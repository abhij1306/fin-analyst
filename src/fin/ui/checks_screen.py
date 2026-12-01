"""Saved checks on the Forensic and Differences screens (SPEC-23 row 5, `fin.checks`): the
company's checks and those for every company, the proposed ones with what they returned when the
assistant proposed them and Confirm and Reject, and the confirmed ones that run with the forensic
tests (a flag check) or the reconciliations (a compare check). Confirm and Reject pass actor `user`
to `fin.checks.decide`, as the CLI does; nothing else changes a check here."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from fin.actor import USER
from fin.audit.errors import DatabaseLocked, FinError, UiActionInvalid
from fin.audit.logger import Run
from fin.checks import decide, list_checks
from fin.services.result import ActionResult, perform
from fin.ui import action_routes
from fin.wording import on_screen

Known = Callable[[Path, str | None], str | None]
SCREENS = {"forensic": None, "differences": "compare"}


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
    """Confirm or reject one proposed check. E008 for another op or no name."""
    if op not in ("confirm", "reject"):
        raise UiActionInvalid(f"unknown check action {op[:20]!r}; nothing changed")
    if not name.strip():
        raise UiActionInvalid("name the check; nothing changed")
    target = "confirmed" if op == "confirm" else "rejected"

    def body(run: Run) -> list[str]:
        decided = decide(run, company, name.strip(), target, actor=USER)
        return [f"check {decided['name']} {target}"]

    args = {"company": company, "name": name.strip(), "via": "ui"}
    return perform(root, f"check {op}", args, body)


def add_checks_routes(app: FastAPI, root: Path, templates: Jinja2Templates, known: Known) -> None:
    @app.post("/checks", response_class=HTMLResponse)
    def checks_post(
        request: Request,
        company: Annotated[str, Form()] = "",
        op: Annotated[str, Form()] = "",
        item: Annotated[str, Form()] = "",
        screen: Annotated[str, Form()] = "forensic",
    ) -> HTMLResponse:
        """Confirm or reject a saved check; the screen it was on again, with the outcome on top."""
        shown = screen if screen in SCREENS else "forensic"
        return action_routes.respond(
            templates, root, request, shown, company, known, lambda co: act(root, co, op, item)
        )

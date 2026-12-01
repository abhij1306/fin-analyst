"""`POST /checks`: Confirm or Reject of a saved check on the Forensic or Differences screen
(SPEC-23 row 5); the screen it was on again, with the outcome on top. The card and the action are
in `fin.ui.checks_card`."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from fin.ui import action_routes
from fin.ui.checks_card import act

Known = Callable[[Path, str | None], str | None]
SCREENS = ("forensic", "differences")


def add_checks_routes(app: FastAPI, root: Path, templates: Jinja2Templates, known: Known) -> None:
    @app.post("/checks", response_class=HTMLResponse)
    def checks_post(
        request: Request,
        company: Annotated[str, Form()] = "",
        action: Annotated[str, Form()] = "",
        item: Annotated[str, Form()] = "",
        screen: Annotated[str, Form()] = "forensic",
    ) -> HTMLResponse:
        """Confirm or reject a saved check; the screen it was on again, with the outcome on top."""
        shown = screen if screen in SCREENS else "forensic"
        return action_routes.respond(
            templates, root, request, shown, company, known, lambda co: act(root, co, action, item)
        )

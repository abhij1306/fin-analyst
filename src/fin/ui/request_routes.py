"""The information request forms of the Engagement screen (SPEC-22 item 14): set an item's due
date and export the list. Each calls the service its CLI command calls (`fin.services.requests`)
with actor `user`; like `POST /act`, each needs the token cookie and this server's Origin, and
answers with the screen again and the outcome on top. fin sends nothing."""

from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from fin.actor import USER
from fin.audit.errors import UiActionInvalid
from fin.services import requests as services
from fin.ui import action_routes
from fin.ui.action_routes import Known


def _given(value: str, name: str) -> str:
    text = value.strip()
    if not text:
        raise UiActionInvalid(f"give the {name}; nothing changed")
    return text


def add_request_routes(app: FastAPI, root: Path, templates: Jinja2Templates, known: Known) -> None:
    @app.post("/requests/due", response_class=HTMLResponse)
    def requests_due(
        request: Request, company: str = Form(""), item: str = Form(""), due: str = Form("")
    ) -> HTMLResponse:
        return action_routes.respond(
            templates,
            root,
            request,
            "engagement",
            company,
            known,
            lambda co: services.set_due(
                root, co, _given(item, "item"), _given(due, "due date"), via="ui", actor=USER
            ),
        )

    @app.post("/requests/export", response_class=HTMLResponse)
    def requests_export(request: Request, company: str = Form("")) -> HTMLResponse:
        return action_routes.respond(
            templates,
            root,
            request,
            "engagement",
            company,
            known,
            lambda co: services.export_requests(root, co, via="ui", actor=USER),
        )

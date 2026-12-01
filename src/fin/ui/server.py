"""The UI server: a small FastAPI app that renders HTML pages (Jinja2, htmx, Basecoat) over fin's
own modules (docs/product.md). Needs the `ui` extra; `fin.cli.ui` imports this module only
when it is there. The screens are read-only; only the POST routes of `action_routes` change data."""

import json
import socket
import webbrowser
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

import uvicorn
from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from fin import __version__
from fin.audit.errors import (
    DatabaseLocked,
    DependencyMissing,
    FinError,
    UiActionInvalid,
    UiUnavailable,
)
from fin.db.conn import held_reads
from fin.fdd import findings as fdd_findings
from fin.services.jobs import Jobs
from fin.status import companies
from fin.ui import format as ui_format
from fin.ui import screens, system_screens
from fin.ui.action_routes import add_action_routes, named
from fin.ui.chat_routes import add_chat_routes
from fin.ui.chat_run import Chat
from fin.ui.checks_screen import add_checks_routes
from fin.ui.csrf import origin_guard
from fin.ui.differences_screen import query_prompt
from fin.ui.diligence_routes import add_diligence_routes
from fin.ui.forensic_screen import add_forensic_routes
from fin.ui.job_routes import WORK, add_job_routes
from fin.ui.metrics_screen import add_metrics_routes
from fin.ui.nav import NAV_GROUPS, SCREENS
from fin.ui.playbook_screen import add_playbook_routes
from fin.ui.security import new_token, protect
from fin.ui.setup import STATIC_DIR, TEMPLATE_DIR
from fin.ui.statements_screen import statement_source as source_of
from fin.ui.system_routes import REPORT_CSP, add_system_routes
from fin.wording import cut, on_screen

DEFAULT_PORT = 8765


LAST_COMPANY = "fin_ui_company"


def known(root: Path, company: str | None) -> str | None:
    """The company; when none is chosen, the only one there is, else None (the screen asks which).
    E001 for one that does not exist."""
    names = companies(root)
    if not company:
        return names[0] if len(names) == 1 else None
    if company not in names:
        raise DependencyMissing(
            f"no company {company!r}: put its files in inbox/{company}/ and ingest them"
        )
    return company


def last_company(root: Path, request: Request) -> str | None:
    """The company last opened in this browser, while it still exists: a screen opened without a
    company shows it; without one, `known` gives the only company or the screen asks which."""
    last = request.cookies.get(LAST_COMPANY)
    return last if last in companies(root) else None


def remember(response: HTMLResponse, company: str | None) -> HTMLResponse:
    """The page, remembering `company` as the one last opened (`last_company`)."""
    if company:
        response.set_cookie(  # NOSONAR
            LAST_COMPANY, company, httponly=True, samesite="strict", path="/"
        )
    return response


def screen_data(
    root: Path, screen: str, company: str | None, request: Request
) -> dict[str, object]:
    """What a screen shows; a company's screen opened with none lists the companies to choose."""
    loader = screens.LOADERS[screen]
    if screen in system_screens.ANY_COMPANY:
        return loader(root, company)  # type: ignore[arg-type]
    if company is None:
        return {"empty": True, "choose": companies(root)}
    if screen in screens.WITH_QUERY:
        return loader(root, company, dict(request.query_params))  # type: ignore[call-arg]
    return loader(root, company)


async def held_request_reads(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Every request reads inside `held_reads`: a database file is opened once per request, not
    once per query (UI-3)."""
    with held_reads():
        return await call_next(request)


def _add_middleware(app: FastAPI, token: str, port: int) -> None:
    app.middleware("http")(origin_guard(port))
    app.middleware("http")(protect(token, port))
    app.middleware("http")(held_request_reads)


def report_response(path: Path) -> FileResponse:
    """HTML opens in the browser, the others download. A sandboxed page has an opaque origin: its
    scripts run, but it cannot use the token cookie or read the server's answers."""
    if path.suffix != ".html":
        return FileResponse(path, filename=path.name)
    return FileResponse(path, headers={"Content-Security-Policy": REPORT_CSP})


def _add_drawer_routes(app: FastAPI, root: Path, templates: Jinja2Templates) -> None:
    """A figure's source, the Differences and Forensic screens' asks, a report file, and the
    Playbook screen's changes."""

    @app.get("/partials/statement-source", response_class=HTMLResponse)
    def statement_source(request: Request, company: str) -> HTMLResponse:
        """One figure of the Statements screen: its source and marks, for the drawer."""
        chosen = known(root, company) or ""
        data = source_of(root, chosen, dict(request.query_params))
        return templates.TemplateResponse(request, "_source.html", {"data": data})

    @app.get("/partials/differences-ask")
    def differences_ask(
        company: str, item: Annotated[list[str] | None, Query()] = None
    ) -> Response:
        """The ticked rows of the Differences screen: the chat opens with a request to the
        assistant to draft one query for them (nothing is sent or changed here)."""
        text = query_prompt(root, known(root, company) or "", item or [])
        where = "/chat/panel?" + urlencode({"company": company, "prefill": text})
        target = json.dumps({"path": where, "target": "#chat", "swap": "outerHTML"})
        return Response(status_code=204, headers={"HX-Location": target})

    @app.get("/report-file")
    def report_file(company: str, name: str) -> FileResponse:
        """A report or export of the company: HTML opens in the browser, the others download."""
        return report_response(screens.report_file(root, named(known, root, company), name))

    add_forensic_routes(app, root, templates, known)
    add_playbook_routes(app, root, templates, known)
    add_metrics_routes(app, root, templates, known)
    add_checks_routes(app, root, templates, known)


def missing_fields(exc: RequestValidationError) -> UiActionInvalid:
    """E008 for a request the route cannot take (a field missing or of the wrong type), in the
    screen's alert instead of FastAPI's validation JSON."""
    errors = exc.errors()
    missing = [str(e["loc"][-1]) for e in errors if e.get("type") == "missing"]
    if missing:
        return UiActionInvalid(f"give the {', '.join(missing)}; nothing changed")
    wrong = ", ".join(cut(e["loc"][-1], 40) for e in errors)
    return UiActionInvalid(f"{wrong} is not valid here; nothing changed")


def error_page(templates: Jinja2Templates, request: Request, exc: FinError) -> HTMLResponse:
    """A refusal in the screen's wording. A read while a job holds the database (E501) is not an
    error page: a part of a page keeps what it shows and asks again (BUSY); a whole page says so
    and loads again."""
    if not (isinstance(exc, DatabaseLocked) and request.method == "GET"):
        error = f"{exc.code}: {on_screen(exc.message)}"
        return templates.TemplateResponse(request, "_error.html", {"error": error}, status_code=400)
    if request.headers.get("hx-request"):
        return HTMLResponse("", headers={"HX-Reswap": "none", "HX-Trigger": ui_format.BUSY})
    return templates.TemplateResponse(
        request, "_busy.html", {}, status_code=503, headers={"Retry-After": "2"}
    )


def _add_error_pages(app: FastAPI, templates: Jinja2Templates) -> None:
    """A refusal, and a request a route cannot take, in the screen's alert."""

    @app.exception_handler(FinError)
    async def fin_error(request: Request, exc: FinError) -> HTMLResponse:
        return error_page(templates, request, exc)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> HTMLResponse:
        return error_page(templates, request, missing_fields(exc))


def create_app(root: Path, token: str, port: int, claude: list[str] | None = None) -> FastAPI:
    """The app for one data folder. `claude` is the command that starts Claude Code (tests give a
    fake one); by default the `claude` on the path."""
    chat = Chat(root, claude)
    jobs = Jobs(root, WORK)
    jobs.recover()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            chat.stop_all()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.chat = chat
    _add_middleware(app, token, port)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    templates = Jinja2Templates(directory=TEMPLATE_DIR)
    ui_format.register(templates.env)
    templates.env.globals["NAV"] = NAV_GROUPS
    templates.env.globals["FDD_CHOICES"] = fdd_findings.CHOICES

    _add_error_pages(app, templates)

    def add_routes(screen: str) -> None:
        @app.get("/" if screen == "home" else f"/{screen}", response_class=HTMLResponse)
        def page(request: Request, company: str | None = None) -> HTMLResponse:
            chosen = known(root, company or last_company(root, request))
            context = {
                "companies": companies(root),
                "company": chosen,
                **screens.frame(root, chosen),
                "screen": screen,
                "version": __version__,
                "data": screen_data(root, screen, chosen, request),
            }
            return remember(templates.TemplateResponse(request, "screen.html", context), chosen)

        @app.get(f"/partials/{screen}", response_class=HTMLResponse)
        def partial(request: Request, company: str | None = None) -> HTMLResponse:
            chosen = known(root, company)
            data = screen_data(root, screen, chosen, request)
            return templates.TemplateResponse(
                request,
                "_choose.html" if data.get("choose") else f"_{screen}.html",
                {"company": chosen, "data": data, "screen": screen},
            )

    for screen_id, _ in SCREENS:
        add_routes(screen_id)

    screen_ids = {screen_id for screen_id, _ in SCREENS}

    @app.get("/partials/tabs", response_class=HTMLResponse)
    def tabs(request: Request, screen: str, company: str | None = None) -> HTMLResponse:
        """The sidebar's screens with their counts: asked again when a job ends (job-done)."""
        if screen not in screen_ids:
            raise DependencyMissing(f"no screen {screen!r}")
        chosen = known(root, company)
        context = {
            "company": chosen,
            "screen": screen,
            "tab_counts": screens.tab_counts(root, chosen),
        }
        return templates.TemplateResponse(request, "_tabs.html", context)

    @app.get("/partials/file-rows", response_class=HTMLResponse)
    def file_rows(request: Request, company: str | None = None) -> HTMLResponse:
        """The Files screen's rows and findings: it asks again while a job runs."""
        chosen = known(root, company)
        context = {"company": chosen, "data": screen_data(root, "files", chosen, request)}
        return templates.TemplateResponse(request, "_file_rows.html", context)

    _add_drawer_routes(app, root, templates)
    add_action_routes(app, root, templates, known)
    add_diligence_routes(app, root, templates, known)
    add_chat_routes(app, root, templates, chat)
    add_job_routes(app, root, templates, known, jobs)
    add_system_routes(app, root, templates, known)
    return app


def check_port(port: int) -> None:
    """Raises E006 when 127.0.0.1:port is taken."""
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise UiUnavailable(f"port {port} is in use; choose another with --port")


def serve(root: Path, port: int, open_browser: bool, announce: Callable[[str], None]) -> None:
    """Run the server until Ctrl-C. `announce(url)` is told the link with the token."""
    check_port(port)
    token = new_token()
    url = f"http://127.0.0.1:{port}/?token={token}"
    app = create_app(root, token, port)
    announce(url)
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)

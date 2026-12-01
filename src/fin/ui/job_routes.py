"""The UI's background jobs (`fin.services.jobs`): `POST /job` queues a long action and
`GET /partials/jobs` shows the company's jobs. The jobs card polls while one is queued or running;
it reads the jobs table, so it shows the same after a reload. A job's actor is always the user."""

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile

from fin.actor import USER
from fin.audit.errors import UiActionInvalid
from fin.dataroom.scan import room_folder
from fin.db.conn import connect
from fin.extract.addon import ADDON_LABELS
from fin.ingest import UNIT_ANSWERS
from fin.paths import audit_db_path
from fin.services import (
    addon,
    dataroom,
    forensic,
    ingest,
    loading,
    questions,
    reconcile,
    reports,
    system,
)
from fin.services.jobs import Jobs, Work, list_jobs
from fin.services.result import ActionResult, Progress, Refused
from fin.status import companies
from fin.ui.actions import ITEM_ID
from fin.uploads import check_length
from fin.wording import cut

LABELS = {
    "export": "Export to Excel",
    "databook": "Build the databook",
    "addon": "Install a PDF add-on",
    "ingest": "Ingest",
    "load": "Load as",
    "reingest": "Re-ingest",
    "unit": "Load with the unit",
    "dataroom-scan": "Scan a data room",
    "dataroom-load": "Load the approved files",
    "report": "Make a report",
    "dashboard": "Build the dashboard",
    "update": "Update fin",
    "rerun": "Run a question again",
    "forensic-run": "Run the forensic tests",
    "reconcile": "Run the reconciliations",
}
CHOICES = {
    "addon": (tuple(ADDON_LABELS), "name"),
    "unit": (tuple(UNIT_ANSWERS), "unit"),
    "report": (reports.REPORT_KINDS, "kind"),
}
ACTIVE = ("queued", "running")
ON_ITEM = {"reingest", "unit", "rerun"}
INSTALL_WIDE = {"addon", "dashboard", "update"}


def _export(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return reports.export_statements(root, company, via="ui", actor=USER, progress=progress)


def _databook(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return reports.build_databook(root, company, via="ui", actor=USER, progress=progress)


def _addon(root: Path, company: str, *, progress: Progress, name: str) -> ActionResult:
    return addon.install_addon(root, name, via="ui", actor=USER, progress=progress)


def _ingest(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return ingest.ingest_inbox(root, company, via="ui", actor=USER, progress=progress)


def _load(
    root: Path, company: str, *, file: str, kind: str, reading: str | None, progress: Progress
) -> ActionResult:
    return loading.load_as(
        root, company, file, kind, reading, via="ui", actor=USER, progress=progress
    )


def _reingest(root: Path, company: str, *, doc_id: int, progress: Progress) -> ActionResult:
    return ingest.reingest_document(root, company, doc_id, via="ui", actor=USER, progress=progress)


def _unit(root: Path, company: str, *, file: str, unit: str, progress: Progress) -> ActionResult:
    return ingest.load_with_unit(root, company, file, unit, via="ui", actor=USER, progress=progress)


def _dataroom_scan(root: Path, company: str, *, folder: str, progress: Progress) -> ActionResult:
    return dataroom.scan_folder(
        root, company, Path(folder), via="ui", actor=USER, progress=progress
    )


def _dataroom_load(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return dataroom.load_plan(root, company, via="ui", actor=USER, progress=progress)


def _report(root: Path, company: str, *, kind: str, progress: Progress) -> ActionResult:
    return reports.generate_report(root, company, kind, via="ui", actor=USER, progress=progress)


def _dashboard(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return system.build_dashboard(root, via="ui", actor=USER, progress=progress)


def _update(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return system.update_fin(root, via="ui", actor=USER, progress=progress)


def _rerun(root: Path, company: str, *, query_id: str, progress: Progress) -> ActionResult:
    return questions.rerun_question(
        root, company, query_id, via="ui", actor=USER, progress=progress
    )


def _forensic_run(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return forensic.run_tests(root, company, via="ui", actor=USER, progress=progress)


def _reconcile(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return reconcile.run_reconciliations(root, company, via="ui", actor=USER, progress=progress)


WORK: dict[str, Work] = {
    "export": _export,
    "databook": _databook,
    "addon": _addon,
    "ingest": _ingest,
    "load": _load,
    "reingest": _reingest,
    "unit": _unit,
    "dataroom-scan": _dataroom_scan,
    "dataroom-load": _dataroom_load,
    "report": _report,
    "dashboard": _dashboard,
    "update": _update,
    "rerun": _rerun,
    "forensic-run": _forensic_run,
    "reconcile": _reconcile,
}


def job_arguments(
    root: Path, company: str, action: str, item: str, choice: str | None, reading: str | None = None
) -> dict[str, Any]:
    """The job's arguments from the form. E008 for a choice the action does not offer, a choice,
    an item or a reading given to one that takes none, or a document or held file that does not
    exist; E814 for a data-room folder that is not one (as `fin dataroom scan`)."""
    if action == "load":
        return loading.check_load(root, company, item, choice or "", reading)
    if reading:
        raise UiActionInvalid(f"{LABELS.get(action, action)} takes no reading; nothing started")
    arguments: dict[str, Any] = {}
    if action in CHOICES:
        values, argument = CHOICES[action]
        if choice is None:
            raise UiActionInvalid(
                f"choose the {action}: one of {', '.join(values)}; nothing was started"
            )
        if choice not in values:
            raise UiActionInvalid(
                f"{action}: {cut(choice)} is not one of {', '.join(values)}; nothing was started"
            )
        arguments[argument] = choice
    elif choice is not None:
        raise UiActionInvalid(f"{action} takes no choice; nothing was started")
    if action == "dataroom-scan":
        if not item.strip():
            raise UiActionInvalid("give the data room's folder; nothing started")
        return arguments | {"folder": str(room_folder(root, Path(item.strip())))}
    if action not in ON_ITEM:
        if item:
            raise UiActionInvalid(f"{LABELS.get(action, action)} takes no item; nothing started")
        return arguments
    if action == "unit":
        ingest.held_for_unit(root, company, item)
        return arguments | {"file": item}
    if action == "rerun":
        questions.saved_question(root, company, item)
        return arguments | {"query_id": item}
    if not ITEM_ID.fullmatch(item):
        raise UiActionInvalid(f"{cut(item)} is not a document id; nothing was started")
    ingest.document(root, company, int(item))
    return arguments | {"doc_id": int(item)}


SUBMITTING = threading.Lock()


def once(jobs: Jobs, company: str, action: str, arguments: dict[str, Any]) -> None:
    """Queue the job unless the same action is queued or running for the company with the same
    arguments: a form sent twice (a double click) queues one job."""
    with SUBMITTING:
        if not _waiting(jobs.root, company, action, arguments):
            jobs.submit(company, action, arguments)


def _waiting(root: Path, company: str, action: str, arguments: dict[str, Any]) -> bool:
    with connect(audit_db_path(root)) as con:
        row = con.execute(
            "SELECT count(*) FROM jobs WHERE company = ? AND action = ? AND arguments = ? "
            "AND state IN ('queued', 'running')",
            [company, action, json.dumps(arguments)],
        ).fetchone()
    return row is not None and row[0] > 0


def jobs_card(root: Path, company: str) -> dict[str, Any]:
    """What the Jobs card shows: the company's latest jobs (company "" before any company exists:
    the install's own) and how each action is named. Every screen with the card uses this."""
    return {"jobs": list_jobs(root, company), "job_labels": LABELS}


def add_job_routes(
    app: FastAPI,
    root: Path,
    templates: Jinja2Templates,
    known: Callable[[Path, str | None], str | None],
    jobs: Jobs,
) -> None:
    def shown(request: Request, company: str, polled: bool = False) -> HTMLResponse:
        """The Jobs card. On the card's own poll (`polled`), job-done is sent when none of the jobs
        it shows is queued or running: the same read decides both, so a card that stops polling
        always tells the screen."""
        card = jobs_card(root, company)
        response = templates.TemplateResponse(request, "_jobs.html", {"company": company, **card})
        if polled and not any(j["state"] in ACTIVE for j in card["jobs"]):
            response.headers["HX-Trigger"] = "job-done"
        return response

    def chosen(company: str | None, install_wide: bool = False) -> str:
        """The company a job names. A job of one company that names none is E008: it never runs
        on the first company instead."""
        if install_wide:
            return known(root, company) or ""
        if not company:
            why = "choose the company" if companies(root) else "there is no company yet"
            raise UiActionInvalid(f"{why}; nothing was started")
        return known(root, company) or ""

    @app.post("/job", response_class=HTMLResponse)
    def job(
        request: Request,
        action: Annotated[str, Form()],
        company: Annotated[str, Form()] = "",
        item: Annotated[str, Form()] = "",
        choice: Annotated[str | None, Form()] = None,
        reading: Annotated[str | None, Form()] = None,
    ) -> HTMLResponse:
        name = chosen(company, action in INSTALL_WIDE)
        once(jobs, name, action, job_arguments(root, name, action, item, choice, reading))
        response = shown(request, name)
        response.headers["HX-Trigger"] = "job-queued"
        return response

    @app.post("/dataroom-upload", response_class=HTMLResponse)
    async def dataroom_upload(request: Request) -> HTMLResponse:
        """A data room as a .zip: saved in its own folder under dataroom/<company>/uploads/ in a
        run of its own (`fin.services.dataroom.save_zip`), then scanned as a job, as a chosen
        folder is."""
        check_length(request.headers.get("content-length"))
        form = await request.form()
        name = chosen(str(form.get("company", "")))
        sent = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
        folder = dataroom.upload_folder(root, name)
        files = [(f.filename or "", f.file) for f in sent]
        saved = dataroom.save_zip(root, name, folder, files, via="ui", actor=USER)
        if isinstance(saved, Refused):
            error = f"{saved.code}: {saved.message} (run {saved.run_id})"
            return templates.TemplateResponse(
                request, "_error.html", {"error": error}, status_code=400
            )
        once(jobs, name, "dataroom-scan", {"folder": str(folder)})
        response = shown(request, name)
        response.headers["HX-Trigger"] = "job-queued"
        return response

    @app.get("/partials/jobs", response_class=HTMLResponse)
    def partial(request: Request, company: str | None = None) -> HTMLResponse:
        """The card asks for itself only while a job is queued or running (HX-Trigger names the
        card); when none is left, job-done tells the screen's other parts to show the result."""
        polled = request.headers.get("HX-Trigger") == "jobs"
        return shown(request, chosen(company, install_wide=True), polled)

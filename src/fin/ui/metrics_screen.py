"""The Metrics screen (Analysis menu; SPEC-23 row 3): the saved metrics of the company picked
(the ones for every company before one is picked) with their status and who decided them, the
proposed ones with their values for the latest periods and Confirm and Reject, the confirmed ones
with Remove, and a form to add one. The Add form proposes and confirms in one action; every change
passes actor `user` to `fin.metrics.saved`, as the CLI does."""

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from fin.actor import USER
from fin.audit.errors import DatabaseLocked, FinError, UiActionInvalid
from fin.audit.logger import Run
from fin.config import load_config
from fin.metrics.export import refresh_analytics
from fin.metrics.formula import PERIODS, UNITS
from fin.metrics.saved import builtin_categories, decide, list_metrics, propose, remove_metric
from fin.report.tables import metric_text
from fin.services.result import ActionResult, Refused, perform
from fin.ui import screens
from fin.wording import on_screen

Known = Callable[[Path, str | None], str | None]
TARGETS = {"confirm": "confirmed", "reject": "rejected", "remove": "withdrawn"}
FIELDS = ("name", "formula", "unit", "label", "category", "category_title", "definition", "periods")


def _shown(root: Path, company: str | None, metric: dict[str, Any]) -> dict[str, Any]:
    """The metric with each value of its preview as the report prints it."""
    unit, times = metric["unit"], metric["unit"] == "times"
    values = []
    for where, rows in metric["values"].items():
        display = load_config(root).display_for(where)
        for row in rows:
            value = None if row["value"] is None else Decimal(row["value"])
            text = metric_text("ratio" if times else unit, value, display, times)
            shown = {"company": where, "period": row["period"], "scope": row["scope"]}
            values.append(shown | {"text": text})
    return metric | {"shown": values, "for": "" if metric["shared"] else company or ""}


def metrics_screen(root: Path, company: str | None) -> dict[str, Any]:
    """`fin metric list` for the company, split by status, with the choices of the add form; the
    code and message when it cannot be read."""
    choices = {"units": UNITS, "periods": PERIODS}
    try:
        found = [_shown(root, company, m) for m in list_metrics(root, company)]
        categories = sorted(builtin_categories() | {m["category"] for m in found})
    except DatabaseLocked:
        raise
    except FinError as error:
        return {"problem": f"{error.code}: {on_screen(error.message)}"} | choices
    by = {s: [m for m in found if m["status"] == s] for s in ("proposed", "confirmed")}
    by["rejected"] = [m for m in found if m["status"] in ("rejected", "withdrawn")]
    return by | choices | {"categories": categories}


def _add(root: Path, form: dict[str, str], company: str | None) -> ActionResult:
    given = {name: (form.get(name) or "").strip() for name in FIELDS}
    target = company if form.get("scope") == "company" else None
    if form.get("scope") == "company" and company is None:
        raise UiActionInvalid(
            "pick a company first, or add the metric for every company; nothing changed"
        )

    def body(run: Run) -> list[str]:
        propose(run, given["name"], given["formula"], unit=given["unit"], label=given["label"],
                category=given["category"], definition=given["definition"], company=target,
                periods=given["periods"] or None,
                category_title=given["category_title"] or None, actor=USER)  # fmt: skip
        decide(run, given["name"], "confirmed", target, actor=USER)
        refresh_analytics(run, None if target is None else [target])
        return [f"metric {given['name']} added for {target or 'every company'}"]

    return perform(root, "metric propose", given | {"company": target, "via": "ui"}, body)


def act(root: Path, form: dict[str, str], company: str | None) -> ActionResult:
    """One change from the screen (`op`: add, confirm, reject or remove). E008 for an unknown op
    or a missing metric name."""
    op, item = form.get("op", ""), (form.get("item") or "").strip()
    if op == "add":
        return _add(root, form, company)
    if op not in TARGETS:
        raise UiActionInvalid(f"unknown metric action {op[:20]!r}; nothing changed")
    if not item:
        raise UiActionInvalid("name the metric; nothing changed")
    target = TARGETS[op]
    where = company if form.get("for") else None

    def body(run: Run) -> list[str]:
        if op == "remove":
            done = remove_metric(run, item, where, actor=USER)
        else:
            done = decide(run, item, target, where, actor=USER)
        if target != "rejected":
            refresh_analytics(run, None if where is None else [where])
        return [f"metric {done['metric']} {target}"]

    return perform(root, f"metric {op}", {"name": item, "company": where, "via": "ui"}, body)


def add_metrics_routes(app: FastAPI, root: Path, templates: Jinja2Templates, known: Known) -> None:
    @app.post("/metrics", response_class=HTMLResponse)
    async def metrics_post(request: Request) -> HTMLResponse:
        """A change on the Metrics screen; the screen again with its outcome on top."""
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        company = known(root, form["company"]) if form.get("company") else None
        try:
            outcome = act(root, form, company)
        except UiActionInvalid as error:
            outcome = Refused.before_run(error)
        context = {
            "company": company,
            "tab_counts": screens.tab_counts(root, company),
            "data": metrics_screen(root, company),
            "screen": "metrics",
            "outcome": outcome,
        }
        return templates.TemplateResponse(request, "_acted.html", context)

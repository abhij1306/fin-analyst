"""The data of each screen, read with fin's own modules (read-only: no screen changes data). A
loader takes the data folder and a company and returns what its template shows. Numbers are
the ones fin returns; the UI adds none (docs/product.md)."""

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, DependencyMissing, EngagementState, FinError
from fin.audit.logger import Run
from fin.config import SCOPES, load_config
from fin.dataroom.load import waiting
from fin.dataroom.scan import awaiting_approval, plan_groups
from fin.diligence import (
    adjustments,
    engagement,
    gates,
    netdebt_items,
    provisions,
    queries,
    stock_groups,
)
from fin.diligence.engagement import rupees
from fin.diligence.product_classes import CLASSES
from fin.fdd import findings as fdd
from fin.findings import list_findings
from fin.map.dictionary import load_accounts
from fin.map.review import open_items, read_pending
from fin.map.review_confirm import BULK_CONFIDENCE, low_confidence
from fin.paths import company_db_path, dictionary_db_path, exports_dir, reports_dir
from fin.reference.compare import comparison
from fin.reference.lines import list_lines
from fin.report.sections import overview as report_overview
from fin.services.addon import offer
from fin.services.dataroom import plan_rows
from fin.services.loading import LOAD_KINDS, readings
from fin.services.profiles import proposed as proposed_profiles
from fin.services.reports import REPORT_KINDS
from fin.services.reviews import KINDS
from fin.status import company_status, waiting_status
from fin.ui import diligence_screens, system_screens, views
from fin.ui.actions import MAX_IDS
from fin.ui.claims_screen import management
from fin.ui.differences_screen import differences_screen
from fin.ui.diligence_screens import screen_run, with_engagement
from fin.ui.file_rows import company_name, file_rows, payroll_waiting
from fin.ui.forensic_screen import forensic_screen
from fin.ui.jobs_card import jobs_card
from fin.ui.metrics_screen import metrics_screen
from fin.ui.playbook_screen import playbook_screen
from fin.ui.statements_screen import statements_screen
from fin.wording import on_screen

REPORT_SUFFIXES = (".html", ".docx", ".pdf", ".xlsx")
Loader = Callable[[Path, str], dict[str, Any]]


def home(root: Path, company: str) -> dict[str, Any]:
    status = company_status(screen_run("home", root, company), company)
    return views.home(status, company_name(root, company) or company)


def frame(root: Path, company: str | None) -> dict[str, Any]:
    """The sidebar's counts and the status bar, from the part of `fin status` they show
    (`waiting_status`): sent with a whole page, after a decision and when a job ends."""
    if company is None:
        return {"tab_counts": {}, "status_bar": []}
    run = screen_run("tabs", root, company)
    status = waiting_status(run, company)
    try:
        unit = load_config(root).display_for(company).unit_label
    except DatabaseLocked:
        raise
    except FinError as error:
        unit = f"not set ({error.code})"
    bar = views.status_bar(status, company, unit, run.run_id)
    return {"tab_counts": views.tab_counts(status), "status_bar": bar}


def _figure(printed: str | None, value: Any) -> str:
    """A finding's figure as the document printed it, else its value in rupees."""
    if printed:
        return printed
    return rupees(value) if value is not None else ""


def files(root: Path, company: str) -> dict[str, Any]:
    status = company_status(screen_run("files", root, company), company)
    findings = list_findings(screen_run("files", root, company), company)
    return {
        "rows": file_rows(root, company, status["inbox_not_ingested"]),
        "name": company_name(root, company),
        "inbox_folder": f"inbox/{company}/",
        "findings": [
            {
                **f,
                "mappings_list": json.loads(f["mappings"] or "[]"),
                "fin_figure": _figure(f["fin_printed"], f["fin_value"]),
                "other_figure": _figure(f["other_printed"], f["other_value"]),
            }
            for f in findings
        ],
        "accept_all": _open_by_document(findings),
        "accounts": _accounts(root),
        **jobs_card(root, company),
        "addon_offer": offer(root, company),
        "plan": _plan(root, company),
        "payroll": payroll_waiting(root, company),
        "profiles": proposed_profiles(root),
        "load_kinds": LOAD_KINDS,
        "readings": readings(root, company),
    }


def _open_by_document(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per document with two or more open findings, their ids: Save all as is takes them in one
    press (UI-3)."""
    groups: dict[tuple[Any, Any, str], list[int]] = {}
    for f in findings:
        if f["status"] == "open":
            key = (f["doc_id"], f["file_id"], f["file_name"])
            groups.setdefault(key, []).append(f["finding_id"])
    names = Counter(name for _, _, name in groups)
    return [
        {"file": name if names[name] == 1 else f"{name} (doc_id {doc})", "ids": bulk_ids(ids)}
        for (doc, _, name), ids in groups.items()
        if len(ids) > 1
    ]


def _accounts(root: Path) -> dict[str, list[tuple[str, str]]]:
    """The dictionary's accounts per statement (account, description): the choices offered; none
    before `fin init`."""
    out: dict[str, list[tuple[str, str]]] = {}
    if not dictionary_db_path(root).is_file():
        return out
    for name, account in load_accounts(root).items():
        out.setdefault(account.statement, []).append((name, account.description))
    return out


def _review_kind(root: Path, company: str, kind: str) -> dict[str, Any]:
    """One review kind's waiting rows under its columns (`fin review list --<kind>` prints the
    same rows), or why it has none (nothing loaded, no open engagement: its code and message). A
    head and a cell come with the class a number column takes."""
    spec = KINDS[kind]
    classes = ["num" if column.num else "" for column in spec.columns]
    out: dict[str, Any] = {
        "kind": kind,
        "title": spec.title,
        "choice": spec.choice,
        "heads": [(column.head, cell) for column, cell in zip(spec.columns, classes, strict=True)],
        "rows": [],
    }
    if not company_db_path(root, company).is_file():
        return out
    try:
        rows = spec.waiting(screen_run("mappings", root, company), company)
    except DatabaseLocked:
        raise
    except EngagementState:
        return out
    except FinError as error:
        return out | {"note": f"{error.code}: {on_screen(error.message)}"}
    out["rows"] = [
        {
            "id": row[spec.id_key],
            "cells": [
                (column.read(row), cell) for column, cell in zip(spec.columns, classes, strict=True)
            ],
            "confidence": row.get("confidence"),
            "low": row.get("confidence") is not None and low_confidence(row),
            "reason": spec.reason(row),
            "proposed": spec.proposed(row),
        }
        for row in rows
    ]
    ready = [r for r in rows if spec.proposed(r) and r.get("confidence") is not None]
    return out | {"bulk": bulk_ids([r[spec.id_key] for r in ready if not low_confidence(r)])}


def bulk_ids(ids: list[int]) -> list[int]:
    """The ids one bulk press takes: at most MAX_IDS, the rest by the next press. Each is still the
    user's own decision, recorded row by row under one run and one backup (UI-3)."""
    return ids[:MAX_IDS]


def _plan(root: Path, company: str) -> dict[str, Any]:
    """The data-room plan (SPEC-13): the files fin can use, with how many are approved and wait
    to load, and what will be skipped."""
    rows = plan_rows(root, company)
    usable, _, skipped = plan_groups(rows)
    shown = bulk_ids([r.file_id for r in awaiting_approval(rows)])
    return {"usable": usable, "skipped": skipped, "waiting": len(waiting(usable)), "bulk": shown}


def mappings(root: Path, company: str) -> dict[str, Any]:
    """Mapping items with a low-confidence flag (confirmed one at a time), the ids a bulk confirm
    takes (a proposal at confidence 0.8 or above), the dictionary's accounts per statement (to
    choose another), and every other review kind with its own bulk confirm (a proposal with a
    confidence of 0.8 or above)."""
    items = [{**i, "low": low_confidence(i)} for i in open_items(read_pending(root, company))]
    return {
        "pending": items,
        "bulk": bulk_ids([i["id"] for i in items if i["account"] and not i["low"]]),
        "bulk_confidence": BULK_CONFIDENCE,
        "accounts": _accounts(root),
        "kinds": [_review_kind(root, company, kind) for kind in KINDS],
        "product_classes": CLASSES,
        "inventory_classes": stock_groups.classes(root),
    }


def _decide_blocked(run: Run, company: str) -> str | None:
    """Why Accept and Reject on a proposed adjustment are disabled: what gate G2 still needs, from
    the check `fin adjust accept|reject` runs; None when they may run (or the gates are off)."""
    status = gates.gate_status(run, company)
    return None if status["gates_off"] else gates.unmet(status["gates"], "G2")


def _query_rows(root: Path, company: str) -> dict[str, Any]:
    run = screen_run("queries", root, company)
    opened = engagement.engagement_status(run, company)["engagement"]
    listed = adjustments.list_adjustments(run, company)
    proposed = any(a["status"] == "proposed" for a in listed)
    return {
        "decide_blocked": _decide_blocked(run, company) if proposed else None,
        "periods": queries.periods_of(opened),
        "scopes": SCOPES,
        "queries": [
            {**q, "amount": rupees(q["amount"])} for q in queries.list_queries(run, company)
        ],
        "adjustments": [{**a, "amount": rupees(a["amount"])} for a in listed],
    }


def queries_screen(root: Path, company: str) -> dict[str, Any]:
    return with_engagement(root, company, lambda: _query_rows(root, company))


def _gates(root: Path, company: str) -> dict[str, Any]:
    status = gates.gate_status(screen_run("gates", root, company), company)
    for at, gate in enumerate(status["gates"]):
        gate["unlocks"] = views.unlocks(gate["unlocks"])
        gate["refusal"] = on_screen(gates.not_ready(status["gates"], gate["gate"], company))
        gate["blocked"] = views.gate_blocked(status["gates"], at) if gate["refusal"] else None
        for line in gate["checklist"]:
            line["fix"] = None if line["ok"] else views.gate_fix(line["text"])
            line["text"] = on_screen(line["text"])
        gate["checklist"].sort(key=lambda line: line["ok"])
    status["next"] = next((g for g in status["gates"] if g["state"] != "approved"), None)
    status["gates_off"] = on_screen(status["gates_off"])
    return status


def gates_screen(root: Path, company: str) -> dict[str, Any]:
    """Each gate's checklist; a failing line names the screen where it is closed (`fix`)."""
    return with_engagement(root, company, lambda: _gates(root, company))


def _fdd_rows(root: Path, company: str) -> dict[str, Any]:
    """The open engagement's FDD findings, with the provision ledgers (F3) and the debt-like items
    (F4) Claude proposed, which the user decides here."""
    run = screen_run("findings", root, company)
    rows = fdd.list_findings(run, company)
    return {
        "findings": [{**r, "amount": rupees(r["amount"]), "flags": fdd.flags(r)} for r in rows],
        "provisions": provisions.list_ledgers(run, company),
        "netdebt_items": [
            {**r, "amount": rupees(r["amount"])} for r in netdebt_items.list_items(run, company)
        ],
    }


def findings_screen(root: Path, company: str) -> dict[str, Any]:
    return with_engagement(root, company, lambda: _fdd_rows(root, company))


def _files_under(base: Path, pattern: str) -> list[str]:
    if not base.is_dir():
        return []
    return sorted(
        p.relative_to(base).as_posix()
        for p in base.glob(pattern)
        if p.is_file()
        and p.suffix in REPORT_SUFFIXES
        and p.resolve().is_relative_to(base.resolve())
    )


def report_files(root: Path, company: str) -> list[str]:
    """The reports and exports of the company, as paths under reports/<company>/, then the
    databooks under exports/<company>/ (databook/<run_id>/databook.xlsx)."""
    databooks = _files_under(exports_dir(root, company), "databook/*/databook.xlsx")
    return _files_under(reports_dir(root, company), "**/*") + databooks


def _file_path(root: Path, company: str, name: str) -> Path:
    if name.startswith("databook/") and name.endswith("/databook.xlsx"):
        return exports_dir(root, company) / name
    return reports_dir(root, company) / name


def reports_screen(root: Path, company: str) -> dict[str, Any]:
    return {
        "files": report_files(root, company),
        "folder": f"reports/{company}/",
        **jobs_card(root, company),
        "kinds": REPORT_KINDS,
        "narratives": system_screens.narratives(root, company),
        **report_overview(root, company),
    }


def report_file(root: Path, company: str, name: str) -> Path:
    """The report file `name` (a path under reports/<company>/). E001 when it is not one of the
    listed files, so a path can never leave the folder."""
    if name not in report_files(root, company):
        raise DependencyMissing(f"no report file {name!r} for {company}")
    return _file_path(root, company, name)


def references_screen(root: Path, company: str) -> dict[str, Any]:
    """Each mapped reference figure beside fin's (SPEC-10), the lines waiting for a mapping, the
    management figures beside the books and the sources that disagree (SPEC-22)."""
    if not company_db_path(root, company).is_file():
        return {"message": f"Nothing is loaded for {company} yet."}
    return {
        **comparison(root, company),
        "lines": list_lines(root, company),
        **management(root, company),
    }


LOADERS: dict[str, Loader] = {
    "home": home,
    "files": files,
    "mappings": mappings,
    "queries": queries_screen,
    "gates": gates_screen,
    "findings": findings_screen,
    "statements": statements_screen,
    "engagement": diligence_screens.engagement_screen,
    "bridge": diligence_screens.bridge_screen,
    "analyses": diligence_screens.analyses_screen,
    "references": references_screen,
    "differences": differences_screen,
    "forensic": forensic_screen,
    "reports": reports_screen,
    "playbook": playbook_screen,
    "metrics": metrics_screen,
    **system_screens.LOADERS,
}
WITH_QUERY = (
    "statements",
    "bridge",
    "differences",
    "analyses",
    "engagement",
    *system_screens.WITH_QUERY,
)

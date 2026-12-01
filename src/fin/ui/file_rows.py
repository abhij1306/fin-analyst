"""One row per file of a company for the Files screen (docs/product.md, SPEC-03): each document (its
current version, loaded or held, with its basis and whether it feeds the current figures:
`fin.basis`), each loaded diligence source file (its profile, the profile's sha256 and where its
unit came from) and operating figures load, each file that failed (the reason ingest wrote to
review/<company>/<file>.error.json) and each inbox file not loaded yet. Counts come from SQL; a
failed row carries its next step (`fin.services.next_steps`). A waiting or failed file whose inbox
copy is there offers Load as (`fin.services.loading`): the kind is the user's or the assistant's to
state, preset only when a confirmed column mapping was proposed for that file."""

import json
from pathlib import Path
from typing import Any

from fin.basis import basis_text, currency_text
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.diligence.remove import format_source, list_sources
from fin.extract.profile_store import rows as profile_rows
from fin.extract.profiles import DATA_FOLDER
from fin.ingest import UNIT_ANSWERS
from fin.ingest_read import sha256_of
from fin.loaded import loaded_content
from fin.paths import company_db_path, inbox_dir, review_dir
from fin.services.next_steps import OTHER_CURRENCY, READ, NextStep, next_step, reading_prompt

DOCUMENTS = """
WITH counts AS (
    SELECT f.doc_id, count(*) AS facts,
        count(DISTINCT r.statement || '|' || r.raw_label) FILTER (WHERE f.account IS NULL)
            AS unmapped,
        count(*) FILTER (WHERE f.read_by LIKE 'ai:%') AS read_by_ai,
        count(*) FILTER (WHERE f.read_by NOT LIKE 'ai:%' AND f.read_by <> 'fin') AS read_by_addon
    FROM facts f JOIN raw_values r ON r.raw_id = f.raw_id
    GROUP BY f.doc_id
), open AS (
    SELECT doc_id, count(*) AS open_findings,
        array_to_string(list_sort(list(DISTINCT coalesce(code, check_name))), ', ') AS open_codes
    FROM findings WHERE status = 'open' GROUP BY doc_id
)
SELECT d.doc_id, d.file_name, d.sha256, d.version, d.fiscal_year, d.scope, d.status, d.ingested_at,
    d.unread_pages, d.run_id, coalesce(c.facts, 0) AS facts, coalesce(c.unmapped, 0) AS unmapped,
    coalesce(c.read_by_ai, 0) AS read_by_ai, coalesce(c.read_by_addon, 0) AS read_by_addon,
    coalesce(o.open_findings, 0) AS open_findings, o.open_codes, d.basis, d.basis_source,
    coalesce(k.figures, 0) AS figures, coalesce(k.current_figures, 0) AS current_figures,
    coalesce(k.current_from, []) AS current_from
FROM documents d LEFT JOIN counts c USING (doc_id) LEFT JOIN open o USING (doc_id)
    LEFT JOIN document_currency k USING (doc_id)
WHERE d.status <> 'superseded'
ORDER BY d.doc_id
"""
HELD = NextStep("Its findings are below: save it as is, or ask the assistant to fix it.")
UNREAD = NextStep(f"{READ} for those pages, or choose a PDF add-on.", ("reading", "addon"))
UNREAD_NO_COPY = NextStep(
    "Choose a PDF add-on, or upload the file again so the assistant can read those pages.",
    ("addon",),
)


def company_name(root: Path, company: str) -> str | None:
    """The name the company was created with on the Files screen, if it was."""
    path = company_db_path(root, company)
    if not path.is_file():
        return None
    with connect(path) as con:
        row = con.execute("SELECT name FROM company_profile ORDER BY created_at LIMIT 1").fetchone()
    return row[0] if row else None


def _inbox_copy(root: Path, company: str, doc: dict[str, Any]) -> str | None:
    """The loaded file's inbox copy (same name and content), relative to the data folder; a
    reading must load a file of that name, so the archived original (named by its sha256) will
    not do. None when the copy is gone."""
    copy = inbox_dir(root, company) / str(doc["file_name"])
    if copy.is_file() and sha256_of(copy) == doc["sha256"]:
        return copy.relative_to(root).as_posix()
    return None


def _document_row(root: Path, company: str, doc: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {**doc, "file": doc["file_name"], "state": doc["status"]}
    row["message"], row["next"], row["prompts"] = None, None, {}
    row["basis_text"], row["currency"] = basis_text(doc), currency_text(doc)
    unread = json.loads(doc["unread_pages"]) if doc["unread_pages"] else []
    if doc["status"] == "held":
        row["code"] = doc["open_codes"]
        row["message"] = (
            f"{doc['open_findings']} open findings: not in current figures until they are "
            "accepted or fixed"
        )
        row["next"] = HELD
    elif unread:
        pages = ", ".join(f"{u['statement']} {_where(u)} ({u['code']})" for u in unread)
        row["message"] = f"statement pages fin did not read: {pages}"
        original = _inbox_copy(root, company, doc)
        row["next"] = UNREAD if original else UNREAD_NO_COPY
        if original:
            why = f"these statement pages were not read: {pages}"
            row["prompts"] = {"reading": reading_prompt(company, original, why, force=True)}
    return row


def _where(unread: dict[str, Any]) -> str:
    """'page 4', or 'sheet 'P&L'' for a workbook sheet not read in full."""
    return f"page {unread['page']}" if unread["page"] is not None else f"sheet {unread['sheet']!r}"


def _failed_row(root: Path, company: str, reason_file: Path) -> dict[str, Any]:
    name = reason_file.name.removesuffix(".error.json")
    try:
        reason = json.loads(reason_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        reason = {"message": f"the reason file {reason_file.name} cannot be read: {exc}"}
    code = reason.get("code")
    context = reason.get("context")
    seen = context.get("seen") if isinstance(context, dict) else None
    currency = isinstance(seen, dict) and seen.get("currency")
    step = OTHER_CURRENCY if currency else next_step(code, company)
    original = (review_dir(root, company) / name).relative_to(root).as_posix()
    why = f"{code} {reason.get('message', '')}"
    prompts: dict[str, Any] = {"reading": reading_prompt(company, original, why, force=False)}
    return {
        "file": name,
        "state": "held" if reason.get("question") else "failed",
        "code": code,
        "message": reason.get("message"),
        "run_id": reason.get("run_id"),
        "next": step,
        "prompts": prompts,
        "units": list(UNIT_ANSWERS) if "unit" in step.offers else [],
    }


def _loaded_since(copy: Path, loaded: set[str]) -> bool:
    """True when the failed file's content is loaded now (a reading of it, or a later ingest):
    content, not the name, since another file may have the same name."""
    return copy.is_file() and sha256_of(copy) in loaded


PAYROLL_WAITING = """
SELECT s.file_id, s.file_name, s.period
FROM source_files s JOIN engagement e ON e.engagement_id = s.engagement_id AND e.status = 'open'
WHERE s.kind = 'payroll' AND s.status = 'loaded'
    AND s.file_id NOT IN (SELECT file_id FROM payroll_units)
ORDER BY s.file_id
"""


def payroll_waiting(root: Path, company: str) -> list[dict[str, Any]]:
    """The open engagement's loaded payroll files whose unit the user has not stated: the Files
    screen asks (`fin payroll confirm-unit`)."""
    path = company_db_path(root, company)
    if not path.is_file():
        return []
    with connect(path) as con:
        return fetch_dicts(con, PAYROLL_WAITING)


OPERATING = """
SELECT o.file_id, o.file_name, o.loaded_at, o.run_id, count(f.figure_id) AS figures
FROM operating_files o LEFT JOIN operating_figures f USING (file_id)
GROUP BY ALL
ORDER BY o.file_id
"""


def _loaded_rows(root: Path, company: str) -> list[dict[str, Any]]:
    """The latest engagement's loaded source files and the operating figures loads: each can be
    deleted when it was loaded by mistake."""
    rows = [
        {"file": s["file_name"], "state": "loaded", "code": None, "next": None,
         "source_id": s["file_id"], "message": format_source(s)}
        for s in list_sources(root, company)
        if s["status"] == "loaded"
    ]  # fmt: skip
    with connect(company_db_path(root, company)) as con:
        loads = fetch_dicts(con, OPERATING)
    return rows + [
        {"file": o["file_name"], "state": "loaded", "code": None, "next": None,
         "figures_id": o["file_id"], "figures": o["figures"],
         "message": f"operating figures load {o['file_id']}: {o['figures']} figures read by Claude"}
        for o in loads
    ]  # fmt: skip


def _mapped(root: Path, company: str) -> dict[str, str]:
    """The kind of each file a confirmed column mapping was proposed for (this company's, or one
    proposed for no company): what Load as presets."""
    found = profile_rows(root, status="confirmed", origin=DATA_FOLDER)
    return {
        r["file_name"]: r["kind"]
        for r in found
        if r["file_name"] and r["company"] in (None, company)
    }


def file_rows(root: Path, company: str, waiting: list[str]) -> list[dict[str, Any]]:
    """Documents first, then the source files and operating figures loads, then failed files,
    then the inbox files waiting (`waiting`: the inbox files whose content is not loaded, from
    `fin.status`)."""
    documents: list[dict[str, Any]] = []
    loaded: set[str] = set()
    loaded_rows: list[dict[str, Any]] = []
    path = company_db_path(root, company)
    if path.is_file():
        with connect(path) as con:
            documents = fetch_dicts(con, DOCUMENTS)
            loaded = set(loaded_content(con))
        loaded_rows = _loaded_rows(root, company)
    rows = [_document_row(root, company, doc) for doc in documents] + loaded_rows
    review = review_dir(root, company)
    reasons = sorted(review.glob("*.error.json")) if review.is_dir() else []
    failed = [_failed_row(root, company, r) for r in reasons]
    failed = [row for row in failed if not _loaded_since(review / row["file"], loaded)]
    shown = {row["file"] for row in failed}
    message = f"waiting in inbox/{company}/: press Ingest, or Load as the kind of file it is"
    offered = failed + [
        {"file": name, "state": "waiting", "code": None, "message": message, "next": None}
        for name in waiting
        if name not in shown
    ]
    mapped = _mapped(root, company)
    inbox = inbox_dir(root, company)
    for row in offered:
        if (inbox / row["file"]).is_file() and not row.get("units"):
            row["load"] = mapped.get(row["file"], "")
    return rows + offered

"""Ingest as a service (docs/product.md, SPEC-03): the loop `fin ingest` and `fin ingest-batch` run:
load the company's inbox."""

import json
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fin.audit.errors import (
    ActionInvalid,
    EngagementState,
)
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.ingest import UNIT_ANSWERS, GivenUnit, Outcome, ingest_file
from fin.ingest_read import read_document, sha256_of
from fin.map.dictionary import load_label_map
from fin.map.review import write_pending
from fin.paths import company_db_path
from fin.plain.load import TABLE, plan
from fin.services import profiles
from fin.wording import no_open_engagement

Batch = list[tuple[str, list[Path]]]


def ensure_company_db(root: Path, company: str) -> bool:
    """Create the company database if missing; True when this call created it."""
    path = company_db_path(root, company)
    existed = path.is_file()
    ensure_database(path, "company")
    return not existed


def discard_if_empty(root: Path, company: str) -> None:
    """Remove a company database this run created when nothing was loaded into it (a first
    ingest where every file failed must not leave an empty company behind)."""
    path = company_db_path(root, company)
    with connect(path) as con:
        row = con.execute(
            "SELECT (SELECT count(*) FROM documents) + (SELECT count(*) FROM source_files) "
            "+ (SELECT count(*) FROM table_files)"
        ).fetchone()
    if row and row[0] == 0:
        path.unlink()
        wal = path.with_name(path.name + ".wal")
        if wal.is_file():
            wal.unlink()


def ingest_files(
    run: Run,
    batch: Batch,
    force: bool,
    reading: Path | None = None,
    unit: GivenUnit | None = None,
    sheets: tuple[str, ...] = (),
    *,
    told: Callable[[str], None] | None = None,
    kept: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Ingest each company's files; returns one line per file, `[i/N] company/file: outcome`.
    `told` gets each line as soon as it is known, and
    `kept` gets each file's outcome as an object (`fin ingest --json`)."""
    config = load_config(run.root)
    total = sum(len(files) for _, files in batch)
    lines: list[str] = []
    for company, files in batch:
        created = ensure_company_db(run.root, company)
        try:
            label_map = load_label_map(run.root, company)
            for path in files:
                outcome = ingest_file(
                    run, config, company, path, label_map,
                    force=force, reading=reading, unit=unit, sheets=sheets,
                )  # fmt: skip
                lines.append(f"[{len(lines) + 1}/{total}] {company}/{path.name}: {outcome.text}")
                _report(lines[-1], outcome_object(company, path, outcome), told, kept)
            write_pending(run, company)
        finally:
            if created:
                discard_if_empty(run.root, company)
    if total == 0:
        lines.append("no files to ingest")
        if told is not None:
            told(lines[-1])
    return lines


def _report(
    line: str,
    data: dict[str, Any],
    told: Callable[[str], None] | None,
    kept: list[dict[str, Any]] | None,
) -> None:
    """Tell `told` the file's line and keep its object in `kept`, for those given."""
    if kept is not None:
        kept.append(data)
    if told is not None:
        told(line)


def outcome_object(company: str, path: Path, outcome: Outcome) -> dict[str, Any]:
    """One file's outcome as `fin ingest --json` prints it."""
    return {
        "company": company,
        "file": path.name,
        "outcome": outcome.state,
        "code": outcome.code,
        "doc_id": outcome.doc_id,
        "periods": list(outcome.periods),
        "findings": outcome.findings,
        "next": outcome.next,
        "skipped_sheets": list(outcome.skipped_sheets),
        "text": outcome.text,
    }


def files_json(files: list[dict[str, Any]], run_id: str | None) -> str:
    """The one JSON object of `fin ingest`, `fin ingest-batch` and `fin dataroom load`
    (docs/commands.md): an entry per file and the run_id."""
    return json.dumps({"files": files, "run_id": run_id}, default=str)


def document(root: Path, company: str, doc_id: int) -> dict[str, object]:
    """The document row; E008 when the company has no document with that id."""
    path = company_db_path(root, company)
    rows = []
    if path.is_file():
        with connect(path) as con:
            rows = fetch_dicts(
                con,
                "SELECT doc_id, file_name, archive_path, reading_path, unit_given, unit_given_by "
                "FROM documents "
                "WHERE doc_id = ?",
                [doc_id],
            )
    if not rows:
        raise ActionInvalid(f"{company} has no document {doc_id}; nothing was started")
    return rows[0]


def check(
    run: Run,
    company: str,
    path: Path,
    kind: str | None,
    profile: str | None = None,
    unit: GivenUnit | None = None,
    sheets: tuple[str, ...] = (),
    swap: bool = False,
) -> dict[str, Any]:
    """`fin ingest <co> <file> --check` (SPEC-23 row 2): what the file would load as, and whether it
    can load now, without loading it. With a kind: the column profile, the period, the unit and
    where it came from, the preconditions (an open engagement, the trial balance before Ledger
    Vouchers) and the preview of `fin profile propose` (the load rolled back). Without one: the
    statements, periods and units fin reads and whether the file is loaded already. As a table:
    the tables it would store, their columns and types. A failure is
    raised with its code and next step, as the load would raise it. Writes nothing to a database."""
    command = f"uv run fin ingest {company} {shlex.quote(str(path))}"
    command += _flags(kind, profile, unit, sheets) + (" --swap-dates" if swap else "")
    if kind is None:
        return _check_statements(run, company, path, unit, sheets) | {"next": command}
    if kind == TABLE:
        return {"company": company, "kind": kind, "file": path.name, "next": command,
                "tables": plan(run.root, company, path)}  # fmt: skip
    if not company_db_path(run.root, company).is_file():
        raise EngagementState(no_open_engagement(company, []))
    shown = profiles.preview(run, company, path, kind, profile, unit, swap)
    return {"company": company, "kind": kind, **shown, "next": command}


def _flags(
    kind: str | None, profile: str | None, unit: GivenUnit | None, sheets: tuple[str, ...]
) -> str:
    """The options of the checked command, so its next step loads the file the same way."""
    words = {stored: answer for answer, stored in UNIT_ANSWERS.items()}
    parts = [] if kind is None else ["--kind", kind]
    parts += [] if profile is None else ["--profile", profile]
    parts += [] if unit is None else ["--unit", words.get(unit.unit, unit.unit)]
    parts += ["--sheets", ",".join(sheets)] if sheets else []
    return "".join(f" {shlex.quote(part)}" for part in parts)


def _check_statements(
    run: Run, company: str, path: Path, unit: GivenUnit | None, sheets: tuple[str, ...]
) -> dict[str, Any]:
    """The statements part of `check`."""
    sha256 = sha256_of(path)
    loaded = None
    if company_db_path(run.root, company).is_file():
        with connect(company_db_path(run.root, company)) as con:
            found = con.execute(
                "SELECT doc_id FROM documents WHERE sha256 = ? ORDER BY version DESC", [sha256]
            ).fetchone()
        loaded = None if found is None else int(found[0])
    document = read_document(
        run, path, company, load_config(run.root), unit, notes=False, sheets=sheets
    )
    return {
        "company": company,
        "file": path.name,
        "kind": "statements",
        "loaded_as": loaded,
        "statements": sorted({r.statement for r in document.rows}),
        "periods": sorted({r.period for r in document.rows}),
        "units": sorted({r.unit_text for r in document.rows if r.unit_text}),
        "facts": len(document.rows),
        "not_read": document.unread,
        "skipped_sheets": document.skipped,
    }

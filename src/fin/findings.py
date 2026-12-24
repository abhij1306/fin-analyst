"""Findings: what a company filed that does not add up, shown to the user instead of rejected.

fin is an analysis tool, not an opinionated one. A balance sheet that does not tie, a subtotal not
equal to its lines, closing cash that does not reconcile, a figure that differs between documents
(a restatement, a quarter vs its year) or from a Claude reading (`fin verify`) is a finding. Only a
file with nothing readable (E1xx/E2xx) fails.

A finding lives in the company database's `findings` table with a status (open, accepted, resolved,
superseded; see db/schema/company.sql), and every finding and status change is appended to the
audit table `findings`.

- Ingest stages each document and runs the validation gates (`fin.validate.gates`) on it. A
  document with open findings is HELD (`documents.status = 'held'`): its facts are kept but left out
  of current figures and metrics until the user decides. A difference with another document
  (cross_document, E404) only informs: which document is used follows from their standing
  (`statement_documents`), and one finding per period and scope lists the lines
  (`document_pairs`).
- Save as is: `fin findings accept` marks findings accepted. A held document with no open findings
  left is checked again against the documents loaded now (a document loaded while it was held was
  never compared with it), so two loaded documents never disagree without a finding; with no new
  finding it is loaded exactly as filed, and its accepted findings stay attached and visible.
- Fix: Claude changes the data with the existing tools. Every held document of the company is
  checked again after `fin sql --write`, `fin review confirm` and `fin map set` (`recheck_held`),
  and so is every loaded document whose facts a confirmation or mapping change mapped (a check that
  could not run before may run now; a loaded document that fails it is held). A new version from
  `fin ingest --force` is checked like any document (it supersedes the earlier version and its
  findings). A finding a check no longer finds becomes resolved; a held document with no open
  findings is loaded. `fin verify` resolves its own findings the same way when run again, and a line
  a later run agrees on resolves earlier readings' open findings on it (`fin.verify`).
"""

import json
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

import duckdb

from fin import period_conflicts
from fin.audit.errors import FindingNotOpen
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts, insert_rows
from fin.db.schema import ensure_database
from fin.paths import company_db_path
from fin.validate.gates import tolerances, validate_document
from fin.validate.not_run import refresh_cross_document
from fin.wording import finding_not_open

FIELDS = (
    "doc_id",
    "file_name",
    "check_name",
    "code",
    "finding",
    "statement",
    "scope",
    "period",
    "label",
    "fin_value",
    "other_value",
    "difference",
    "fin_printed",
    "other_printed",
    "fin_source",
    "other_source",
    "other_file",
    "other_sha256",
    "fact_id",
    "read_by",
    "message",
    "mappings",
)
ACROSS = ("cross_document", "unit_sanity")
SAME = (
    "doc_id",
    "check_name",
    "finding",
    "statement",
    "scope",
    "period",
    "label",
    "fin_value",
    "other_value",
    "other_file",
)


def _audit(run: Run, company: str, con: duckdb.DuckDBPyConnection, ids: list[int]) -> None:
    """Append the findings `ids`, as they are now, to the audit table `findings`."""
    if not ids:
        return
    result = con.execute(
        f"SELECT finding_id, status, {', '.join(FIELDS)} FROM findings "
        "WHERE list_contains(?::BIGINT[], finding_id) ORDER BY finding_id",
        [ids],
    )
    columns = [c[0] for c in result.description]
    for row in result.fetchall():
        run.record("findings", {"company": company, **dict(zip(columns, row, strict=True))})


def set_status(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, ids: list[int], status: str
) -> None:
    if not ids:
        return
    con.execute(
        "UPDATE findings SET status = ?, status_run_id = ?, status_at = ? "
        "WHERE list_contains(?::BIGINT[], finding_id)",
        [status, run.run_id, utcnow(), ids],
    )
    _audit(run, company, con, ids)


def _add(
    run: Run, con: duckdb.DuckDBPyConnection, rows: list[dict[str, Any]], file_id: int | None
) -> list[int]:
    """Store new open findings in one insert; their ids, in order."""
    ids = [
        i
        for (i,) in con.execute(
            "SELECT nextval('findings_seq') FROM range(?)", [len(rows)]
        ).fetchall()
    ]
    now = utcnow()
    insert_rows(
        con,
        "findings",
        [
            [i, *(row.get(f) for f in FIELDS), file_id, "open", run.run_id, now, run.run_id, now]
            for i, row in zip(ids, rows, strict=True)
        ],
        f"finding_id, {', '.join(FIELDS)}, file_id, status, run_id, recorded_at, status_run_id, "
        "status_at",
    )
    return ids


def record(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    rows: list[dict[str, Any]],
    where: str,
    params: list[Any],
    file_id: int | None = None,
) -> None:
    """Store one run of a check: each row not already an open or accepted finding is added (open);
    an open or accepted finding matching `where` (the scope the check covered) that the run did not
    find again is resolved. An accepted difference with another document whose lines changed since
    is one it did not find: the changed one is added, open. `file_id`: the diligence source file
    the findings are on (no doc_id)."""
    result = con.execute(
        f"SELECT finding_id, status, message, {', '.join(SAME)} FROM findings "
        f"WHERE status IN ('open', 'accepted') AND {where}",
        params,
    )
    existing = {tuple(row[3:]): row[:3] for row in result.fetchall()}
    found: set[int] = set()
    reworded: list[int] = []
    fresh: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = tuple(row.get(field) for field in SAME)
        kept, status, message = existing.get(key, (None, None, None))
        changed = row["check_name"] in ACROSS and message != row["message"]
        if kept is None or (changed and status == "accepted"):
            fresh.setdefault(key, row)
            continue
        found.add(kept)
        if message != row["message"]:
            reworded.append(kept)
        if "mappings" in row:
            con.execute(
                "UPDATE findings SET mappings = ?, message = ?, difference = ? "
                "WHERE finding_id = ?",
                [row["mappings"], row["message"], row["difference"], kept],
            )
    added = _add(run, con, list(fresh.values()), file_id)
    _audit(run, company, con, [*reworded, *added])
    set_status(run, company, con, [i for i, *_ in existing.values() if i not in found], "resolved")


_HOLDING = """
SELECT count(*) FROM findings f JOIN documents d ON d.doc_id = f.doc_id
WHERE d.doc_id = ? AND f.status = 'open'
    AND f.check_name NOT IN ('verify_reading', 'cross_document')
    AND NOT (f.check_name = 'unit_sanity' AND d.basis IS NOT DISTINCT FROM 'audited' AND EXISTS (
        SELECT 1 FROM documents o WHERE o.sha256 = f.other_sha256
            AND o.status IN ('loaded', 'held') AND o.basis IS DISTINCT FROM 'audited'))
"""


def holding(con: duckdb.DuckDBPyConnection, doc_id: int) -> int:
    """How many open findings hold the document. A `fin verify` finding and a difference with
    another document never do, and a unit difference never holds an audited document against one
    that is not."""
    row = con.execute(_HOLDING, [doc_id]).fetchone()
    assert row is not None
    return int(row[0])


def differences(con: duckdb.DuckDBPyConnection, doc_id: int) -> list[str]:
    """What the document's open findings against another document say."""
    return [
        message
        for (message,) in con.execute(
            "SELECT message FROM findings WHERE doc_id = ? AND status = 'open' "
            "AND check_name = 'cross_document' ORDER BY finding_id",
            [doc_id],
        ).fetchall()
    ]


def _settle(con: duckdb.DuckDBPyConnection, doc_id: int) -> int:
    """Hold the document while open findings hold it (`holding`), else load it. Returns their
    number."""
    open_findings = holding(con, doc_id)
    con.execute(
        "UPDATE documents SET status = ? WHERE doc_id = ?",
        ["held" if open_findings else "loaded", doc_id],
    )
    return open_findings


def check_document(run: Run, company: str, con: duckdb.DuckDBPyConnection, doc_id: int) -> int:
    """Apply the years a staged or held document states (`fin.period_conflicts`: a conflict is a
    finding), run the validation gates on it, record its findings, and hold the document while
    open ones hold it (else load it). Returns the number of findings that hold it."""
    rows = period_conflicts.check(run, con, doc_id) + validate_document(run, company, con, doc_id)
    record(run, company, con, rows, "doc_id = ? AND check_name <> 'verify_reading'", [doc_id])
    open_findings = _settle(con, doc_id)
    refresh_cross_document(con, run.run_id)
    recheck_stock(run, company, con)
    return open_findings


def recheck_stock(run: Run, company: str, con: duckdb.DuckDBPyConnection) -> None:
    """The stock against inventories findings again, after the statements changed."""
    from fin.diligence.stock import recheck_inventories

    recheck_inventories(run, company, con, tolerances(con)["cross_document"])


def supersede(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, doc_id: int, sha256: str
) -> None:
    """Mark the earlier versions of a file (loaded or held) and their findings superseded by
    `doc_id`."""
    earlier = [
        d
        for (d,) in con.execute(
            "UPDATE documents SET status = 'superseded', superseded_by = ? "
            "WHERE sha256 = ? AND doc_id <> ? AND status IN ('loaded', 'held') RETURNING doc_id",
            [doc_id, sha256, doc_id],
        ).fetchall()
    ]
    if earlier:
        marks = ", ".join("?" for _ in earlier)
        ids = con.execute(
            f"SELECT finding_id FROM findings WHERE doc_id IN ({marks}) "
            "AND status IN ('open', 'accepted')",
            earlier,
        ).fetchall()
        set_status(run, company, con, [i for (i,) in ids], "superseded")


def recheck_held(run: Run, company: str, changed: Iterable[int] = ()) -> list[dict[str, Any]]:
    """Check every held document of the company again (after a fix), and the loaded documents in
    `changed` (whose facts the fix changed): a loaded one that now fails is held. Returns one row
    per document: doc_id, file, open findings, status now."""
    path = company_db_path(run.root, company)
    if not path.is_file():
        return []
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        held = con.execute(
            "SELECT doc_id, file_name FROM documents WHERE status = 'held' "
            "OR (status = 'loaded' AND list_contains(?::BIGINT[], doc_id)) ORDER BY doc_id",
            [list(changed)],
        ).fetchall()
        out = []
        for doc_id, file_name in held:
            with transaction(con):
                open_findings = check_document(run, company, con, doc_id)
            status = "held" if open_findings else "loaded"
            out.append(
                {"doc_id": doc_id, "file": file_name, "open": open_findings, "status": status}
            )
            run.event(
                "findings",
                f"rechecked doc_id {doc_id}: {open_findings} open findings, {status}",
                file=f"{company}/{file_name}",
            )
    return out


def _after_accept(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    doc_id: int,
    file_name: str,
    status: str,
    open_findings: int,
) -> dict[str, Any]:
    """A document whose findings were accepted: held with none open left, it is checked again
    against the loaded documents (ST-9) and loads only when that finds nothing new. An accepted
    `period_conflict` makes its years win first (`fin.period_conflicts.override`; E202 when that
    would leave rows in no period: nothing accepted)."""
    if status == "held" and open_findings == 0:
        if period_conflicts.accepted(con, doc_id):
            period_conflicts.override(run, con, doc_id)
        open_findings = check_document(run, company, con, doc_id)
        status = "held" if open_findings else "loaded"
        outcome = (
            f"{open_findings} new findings, still held"
            if open_findings
            else "loaded as filed: its findings were accepted"
        )
        run.event(
            "findings",
            f"doc_id {doc_id} checked again against the loaded documents: {outcome}",
            file=f"{company}/{file_name}",
        )
    return {"doc_id": doc_id, "file": file_name, "open": open_findings, "status": status}


def accept(run: Run, company: str, ids: list[int]) -> list[dict[str, Any]]:
    """Save as is: mark open findings accepted. A held document with no open findings left is
    loaded as filed, and so is a held source file with no open `not_read` finding left
    (`fin.diligence.loading.release`). E406 (nothing changed) for an id that is not an open
    finding of the company. Returns one row per document the findings belong to (doc_id, file,
    open findings, status), then one per diligence source file (file_id instead of doc_id)."""
    path = company_db_path(run.root, company)
    if not path.is_file():
        raise FindingNotOpen(f"no database for company {company!r}; nothing accepted")
    ensure_database(path, "company")
    with connect(path, write=True) as con, transaction(con):
        states = dict(
            con.execute(
                "SELECT finding_id, status FROM findings "
                "WHERE list_contains(?::BIGINT[], finding_id)",
                [ids],
            ).fetchall()
        )
        for finding_id in ids:
            if (now := states.get(finding_id)) != "open":
                state = "no such finding" if now is None else f"it is {now}"
                raise FindingNotOpen(
                    finding_not_open(
                        f"finding {finding_id} of {company} is not open ({state}); nothing accepted"
                    )
                )
        set_status(run, company, con, ids, "accepted")
        docs = con.execute(
            "SELECT d.doc_id, d.file_name, d.status FROM documents d WHERE d.doc_id IN "
            "(SELECT doc_id FROM findings WHERE list_contains(?::BIGINT[], finding_id)) "
            "ORDER BY d.doc_id",
            [ids],
        ).fetchall()
        out = [
            _after_accept(run, company, con, doc_id, name, status, holding(con, doc_id))
            for doc_id, name, status in docs
        ]
        refresh_cross_document(con, run.run_id)
        files = con.execute(
            "SELECT s.file_id, s.file_name, s.status, (SELECT count(*) FROM findings o "
            "WHERE o.file_id = s.file_id AND o.status = 'open') FROM source_files s "
            "WHERE s.file_id IN (SELECT file_id FROM findings "
            "WHERE list_contains(?::BIGINT[], finding_id)) ORDER BY s.file_id",
            [ids],
        ).fetchall()
        from fin.diligence.loading import release

        out += [
            {
                "file_id": file_id,
                "file": name,
                "open": open_findings,
                "status": release(run, company, con, file_id),
            }
            for file_id, name, _, open_findings in files
        ]
    return out


_LIST_SQL = """
SELECT f.finding_id, f.status, f.code, f.check_name, f.finding, f.doc_id, f.file_id, f.file_name,
       d.status AS document_status, f.statement, f.scope, f.period, f.label, f.fin_value,
       f.other_value, f.difference, f.fin_printed, f.other_printed, f.fin_source, f.other_source,
       f.other_file, f.message, f.mappings
FROM findings f
LEFT JOIN documents d ON d.doc_id = f.doc_id
WHERE f.status IN ('open', 'accepted')
ORDER BY f.status DESC, f.doc_id, f.finding_id
"""


_LINES_SQL = """
SELECT f.finding_id, v.statement, v.account, v.value, v.other_value,
    (SELECT string_agg(s.source_ref, ', ' ORDER BY s.fact_id) FROM fact_sources s
        WHERE list_contains(v.fact_ids, s.fact_id)) AS source,
    (SELECT string_agg(s.source_ref, ', ' ORDER BY s.fact_id) FROM fact_sources s
        WHERE list_contains(v.other_fact_ids, s.fact_id)) AS other_source
FROM findings f
JOIN documents o ON o.sha256 = f.other_sha256 AND o.status IN ('loaded', 'held')
JOIN document_pairs v
    ON v.doc_id = f.doc_id AND v.other_doc_id = o.doc_id AND v.period = f.period
    AND v.scope = f.scope
    AND v.account = coalesce(f.label, v.account)
    AND v.statement = coalesce(f.statement, v.statement)
WHERE f.status IN ('open', 'accepted') AND f.check_name IN ('cross_document', 'unit_sanity')
    AND abs(coalesce(v.difference, v.other_value, v.value))
        > CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2))
ORDER BY f.finding_id,
    array_position(['profit_and_loss', 'balance_sheet', 'cash_flow'], v.statement),
    greatest(abs(coalesce(v.value, 0)), abs(coalesce(v.other_value, 0))) DESC, v.account
"""


def open_ids(run: Run, company: str) -> list[int]:
    path = company_db_path(run.root, company)
    if not path.is_file():
        return []
    with connect(path) as con:
        rows = con.execute("SELECT finding_id FROM findings WHERE status = 'open'").fetchall()
    return [finding_id for (finding_id,) in rows]


def list_findings(run: Run, company: str) -> list[dict[str, Any]]:
    """Open findings first, then accepted ones, with both values and both sources; a difference
    with another document has its `lines` over the tolerance (`document_pairs`)."""
    path = company_db_path(run.root, company)
    if not path.is_file():
        return []
    ensure_database(path, "company")
    with connect(path) as con:
        result = con.execute(_LIST_SQL)
        columns = [c[0] for c in result.description]
        rows = [
            {"company": company, **dict(zip(columns, row, strict=True))}
            for row in result.fetchall()
        ]
        lines: dict[int, list[dict[str, Any]]] = {}
        if any(row["check_name"] in ACROSS for row in rows):
            for line in fetch_dicts(con, _LINES_SQL):
                lines.setdefault(line.pop("finding_id"), []).append(line)
        return [
            row | {"lines": lines[row["finding_id"]]} if row["finding_id"] in lines else row
            for row in rows
        ]


def format_line(line: dict[str, Any]) -> str:
    """One line of a difference with another document: that document's figure, then this one's."""
    other = _shown(None, line["other_value"]) + (
        f" ({line['other_source']})" if line["other_source"] else ""
    )
    here = _shown(None, line["value"]) + (f" ({line['source']})" if line["source"] else "")
    return f"{line['account']}: {other} -> {here}"


def _shown(printed: str | None, value: Any) -> str:
    """The figure as the document printed it (in its own unit), else the value in rupees."""
    if printed:
        return f"{printed} as printed"
    return f"₹{Decimal(str(value)):,}" if value is not None else "-"


def compared(row: dict[str, Any]) -> str:
    """This document's figure and what it was compared with, each with its source: the line
    `fin findings list` shows under a finding's message."""
    fin = f"{_shown(row['fin_printed'], row['fin_value'])} at {row['fin_source'] or '-'}"
    other_where = " ".join(x for x in (row["other_file"], row["other_source"]) if x) or "-"
    other = f"{_shown(row['other_printed'], row['other_value'])} at {other_where}"
    return f"this document: {fin}; compared with: {other}"


def _has_figures(row: dict[str, Any]) -> bool:
    keys = ("fin_printed", "fin_value", "other_printed", "other_value")
    return any(row[key] is not None for key in keys)


def located(row: dict[str, Any]) -> str:
    """The file a finding is on, and what it is loaded as."""
    if row["doc_id"] is not None:
        return f"{row['file_name']} (doc_id {row['doc_id']}, {row['document_status']})"
    if row["file_id"] is not None:
        return f"{row['file_name']} (source file_id {row['file_id']})"
    figures = row["statement"] == "operating_figures"
    return f"{row['file_name']} ({'operating figures' if figures else 'stated figure'})"


def format_finding(row: dict[str, Any], listed: set[str] | None = None) -> str:
    """What and where, then this document's figure and what it was compared with (each line that
    differs, the other document's figure first, for a difference with another document); then
    the mappings behind it, but for those in `listed`, which takes the ones shown."""
    head = (
        f"#{row['finding_id']} {row['status']} {row['code'] or row['check_name']} "
        f"{row['company']}/{located(row)}: {row['message']}"
    )
    differing = row.get("lines")
    lines = [head, *([] if differing or not _has_figures(row) else [f"    {compared(row)}"])]
    lines += [f"    {text}" for text in map(format_line, differing or [])]
    if any(line["statement"] == "profit_and_loss" for line in differing or []):
        lines.append(
            "    to put an earlier year on this basis: `fin adjust propose "
            f"{row['company']} --period <year> --finding {row['finding_id']} ...`"
        )
    for m in json.loads(row["mappings"] or "[]"):
        shown = (
            f"    mapping #{m['mapping_id']} ({m['source']}): {m['statement']} {m['label']!r} -> "
            f"{m['account']}; if it is wrong, change it with `fin map set`"
        )
        if listed is None or f"{row['company']} {shown}" not in listed:
            lines.append(shown)
        if listed is not None:
            listed.add(f"{row['company']} {shown}")
    return "\n".join(lines)

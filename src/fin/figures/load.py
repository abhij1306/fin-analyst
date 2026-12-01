"""`fin figures load|list|delete`: an operating figures reading loaded into the company database.

Loading the same document again (by its sha256) replaces its figures; another document's figure
for the same period, scope, item and measure is kept, and operating_figures_current shows the
later load. Two documents that state different values for one of them are an
`operating_differs` finding (view operating_figures_differ), recorded by the load that comes
second: shown neutrally, the user accepts it or has it fixed. The document and the reading are
archived (`archive/<company>/<sha256>.<ext>`, `<sha256>.reading.csv`) so a figure's source can
be opened and its reading checked again. Every figure keeps its source (page or Sheet!Cell of the
document) and `read_by` 'ai:claude': whether a figure Claude read is trusted is the user's
decision. No engagement is needed: operating figures are the company's, like its statements.
"""

import hashlib
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, no_company_message, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.loading import archive_copy, archive_reading
from fin.figures.measures import confirmed
from fin.figures.reading import read_figures
from fin.findings import record
from fin.paths import company_db_path
from fin.query.write import backup
from fin.wording import Worded

READ_BY = "ai:claude"
CHECK = "operating_differs"
_INSERT = (
    "INSERT INTO operating_figures (file_id, line, fiscal_year, period, period_end, period_months, "
    "scope, item, measure, unit_of_measure, value, value_as_printed, page, sheet, cell, read_by, "
    "run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _database(root: Path, company: str) -> Path:
    path = company_db_path(root, company)
    if not path.is_file():
        raise DependencyMissing(no_company_message(company))
    return path


def _finding(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_name": r["file_name"],
        "check_name": CHECK,
        "finding": CHECK,
        "statement": "operating_figures",
        "scope": r["scope"],
        "period": r["period"],
        "label": f"{r['item']}: {r['measure']}",
        "fin_value": r["value"],
        "other_value": r["other_value"],
        "difference": r["difference"],
        "fin_printed": r["value_as_printed"],
        "other_printed": r["other_printed"],
        "fin_source": r["source"],
        "other_file": r["other_file"],
        "other_source": r["other_source"],
        "other_sha256": r["other_sha256"],
        "read_by": READ_BY,
        "message": (
            f"{r['file_name']} and {r['other_file']} state {r['measure']} of {r['item']} for "
            f"{r['period']} differently ({r['unit_of_measure']}); the later file's figure is "
            "current (view operating_figures_differ)"
        ),
    }


def record_differences(run: Run, company: str, con: duckdb.DuckDBPyConnection) -> int:
    """Record the operating figures two documents state differently as findings (and resolve
    those that no longer differ); the number that differ now."""
    rows = fetch_dicts(con, "SELECT * FROM operating_figures_differ ORDER BY period, item, measure")
    record(run, company, con, [_finding(r) for r in rows], f"check_name = '{CHECK}'", [])
    return len(rows)


def load(run: Run, company: str, document: Path, reading: Path) -> dict[str, Any]:
    """Load the reading of `document`; E725/E726 (nothing loaded)."""
    path = _database(run.root, company)
    figures = read_figures(
        reading, load_config(run.root).fiscal_year_start_month, confirmed(run.root)
    )
    sha256 = hashlib.sha256(document.read_bytes()).hexdigest()
    backup(run.root, path, run)
    archive = archive_copy(run, company, document, sha256)
    reading_sha, reading_path = archive_reading(run, company, reading)
    with connect(path, write=True) as con, run.holding(), transaction(con):
        old = con.execute(
            "DELETE FROM operating_files WHERE sha256 = ? RETURNING file_id", [sha256]
        ).fetchall()
        for (file_id,) in old:
            con.execute("DELETE FROM operating_figures WHERE file_id = ?", [file_id])
        (new,) = con.execute(
            "INSERT INTO operating_files (file_name, sha256, archive_path, reading_name, "
            "reading_sha256, reading_path, run_id, loaded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "RETURNING file_id",
            [document.name, sha256, archive, reading.name, reading_sha, reading_path, run.run_id,
             utcnow()],
        ).fetchall()  # fmt: skip
        con.executemany(
            _INSERT,
            [[new[0], f.line, f.fiscal_year, f.period, f.period_end, f.period_months, f.scope,
              f.item, f.measure, f.unit_of_measure, f.value, f.raw, f.page, f.sheet, f.cell,
              READ_BY, run.run_id] for f in figures],
        )  # fmt: skip
        differ = record_differences(run, company, con)
    run.event("figures", f"{len(figures)} operating figures read from {document.name} loaded")
    return {"company": company, "file": document.name, "file_id": new[0], "figures": len(figures),
            "replaced": len(old), "measures": sorted({f.measure for f in figures}),
            "periods": sorted({f.period for f in figures}), "read_by": READ_BY,
            "archive_path": archive, "reading_path": reading_path, "differ": differ}  # fmt: skip


def format_load(company: str, document: Path, found: dict[str, Any]) -> list[str]:
    """What `fin figures load` and the Files screen's Load as say about one load."""
    differ = found["differ"]
    said = f"{differ} operating figures differ between documents (findings, not failures)"
    cli = f"{said}: `fin findings list {company}`"
    findings = Worded(cli, f"{said}: see Findings on filed data")
    return [
        f"{company}/{document.name}: {found['figures']} operating figures loaded "
        f"({', '.join(found['measures'])}; {', '.join(found['periods'])}), read by Claude, "
        "not verified",
        *([f"replaces the earlier load of {document.name}"] if found["replaced"] else []),
        *([findings] if differ else []),
    ]


def list_figures(root: Path, company: str, measure: str | None = None) -> list[dict[str, Any]]:
    """The current operating figures (of one measure when given), with file and source."""
    with connect(_database(root, company)) as con:
        return fetch_dicts(
            con,
            "SELECT period, scope, item, measure, unit_of_measure, value, value_as_printed, "
            "file_id, file_name, source, read_by FROM operating_figures_current "
            "WHERE ? IS NULL OR measure = ? ORDER BY measure, period_end, item, scope",
            [measure, measure],
        )

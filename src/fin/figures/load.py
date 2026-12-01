"""`fin figures load|list`: an operating figures reading loaded into the company database.

Loading the same document again (by its sha256) replaces its figures; another document's figure
for the same period, scope, item and measure is kept, and operating_figures_current shows the
later load. Every figure keeps its source (page or Sheet!Cell of the document) and `read_by`
'ai:claude': whether a figure Claude read is trusted is the user's decision. No engagement is
needed: operating figures are the company's, like its statements.
"""

import hashlib
from pathlib import Path
from typing import Any

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, no_company_message, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.figures.measures import confirmed
from fin.figures.reading import read_figures
from fin.paths import company_db_path
from fin.query.write import backup

READ_BY = "ai:claude"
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


def load(run: Run, company: str, document: Path, reading: Path) -> dict[str, Any]:
    """Load the reading of `document`; E725/E726 (nothing loaded)."""
    path = _database(run.root, company)
    figures = read_figures(
        reading, load_config(run.root).fiscal_year_start_month, confirmed(run.root)
    )
    sha256 = hashlib.sha256(document.read_bytes()).hexdigest()
    backup(run.root, path, run)
    with connect(path, write=True) as con, transaction(con):
        old = con.execute(
            "DELETE FROM operating_files WHERE sha256 = ? RETURNING file_id", [sha256]
        ).fetchall()
        for (file_id,) in old:
            con.execute("DELETE FROM operating_figures WHERE file_id = ?", [file_id])
        (new,) = con.execute(
            "INSERT INTO operating_files (file_name, sha256, reading_name, run_id, loaded_at) "
            "VALUES (?, ?, ?, ?, ?) RETURNING file_id",
            [document.name, sha256, reading.name, run.run_id, utcnow()],
        ).fetchall()
        con.executemany(
            _INSERT,
            [[new[0], f.line, f.fiscal_year, f.period, f.period_end, f.period_months, f.scope,
              f.item, f.measure, f.unit_of_measure, f.value, f.raw, f.page, f.sheet, f.cell,
              READ_BY, run.run_id] for f in figures],
        )  # fmt: skip
    run.event("figures", f"{len(figures)} operating figures read from {document.name} loaded")
    return {"company": company, "file": document.name, "file_id": new[0], "figures": len(figures),
            "replaced": len(old), "measures": sorted({f.measure for f in figures}),
            "periods": sorted({f.period for f in figures}), "read_by": READ_BY}  # fmt: skip


def list_figures(root: Path, company: str, measure: str | None = None) -> list[dict[str, Any]]:
    """The current operating figures (of one measure when given), with file and source."""
    with connect(_database(root, company)) as con:
        return fetch_dicts(
            con,
            "SELECT period, scope, item, measure, unit_of_measure, value, value_as_printed, "
            "file_name, source, read_by FROM operating_figures_current "
            "WHERE ? IS NULL OR measure = ? ORDER BY measure, period_end, item, scope",
            [measure, measure],
        )

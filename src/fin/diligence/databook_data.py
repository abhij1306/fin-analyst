"""`fin databook <co>`: what the versioned databook holds (SPEC-22 item 13), read from the views on
the latest engagement, open or closed.

Each sheet is one table of `fin.diligence.analysis_tables` marked `databook`, in that list's order
(`fin sql` shows the same rows): money is converted to the display unit in SQL (`display_value`,
config.toml [display]); shares and margins are fractions; every table carries its evidence class
(`confirmed`, `management`, `inference`, `open`). The statements are `fin statements` rows, each
with its evidence class (`fact_classes`). The Checks table is `databook_checks`
(db/schema/databook.sql): each row must read 0 and says "not 0" when it does not, or "not
computed" with the reason when an input is missing. Every playbook rule a table read is named on
the Summary with its value and source.
"""

from pathlib import Path
from typing import Any

from fin.audit.errors import DiligenceReportUnavailable, ReportRenderFailed
from fin.audit.logger import Run
from fin.config import Display
from fin.db.rows import fetch_dicts
from fin.diligence import analyses
from fin.diligence.engagement import company_database
from fin.paths import company_db_path
from fin.statements import statement_rows


def _statements(root: Path, company: str, display: Display) -> dict[str, Any]:
    """The standard statements, or why there are none (E601 is a sheet note, not a failure)."""
    try:
        return {"rows": statement_rows(root, company, display=display), "note": None}
    except ReportRenderFailed as error:
        return {"rows": [], "note": f"{error.code}: {error.message}"}


def collect(run: Run, company: str, display: Display) -> dict[str, Any]:
    """Everything the databook shows, for the latest engagement. E873 when the company has no
    database or no engagement."""
    if not company_db_path(run.root, company).is_file():
        raise DiligenceReportUnavailable(f"no database for {company}; ingest its documents first")
    with company_database(run, company) as con:
        engagement = fetch_dicts(
            con, "SELECT * FROM engagement ORDER BY engagement_id DESC LIMIT 1"
        )
        if not engagement:
            raise DiligenceReportUnavailable(
                f"{company} has no engagement; open one first (/diligence), then build the databook"
            )
        tables = analyses.read(con, run.root, company, "databook", display)
        classes = fetch_dicts(
            con, "SELECT account, period, scope, class, class_basis FROM fact_classes"
        )
    checks = next(t["rows"] for t in tables if t["name"] == "checks")
    return {
        "company": company,
        "engagement": engagement[0],
        "tables": tables,
        "statements": _statements(run.root, company, display),
        "classes": {(c["account"], c["period"], c["scope"]): c for c in classes},
        "checks": {
            "not_zero": sum(row["status"] == "not 0" for row in checks),
            "not_zero_rows": [
                " ".join(str(row[k]) for k in ("check_name", "period", "scope") if row[k])
                for row in checks
                if row["status"] == "not 0"
            ],
            "not_computed": sum(row["status"] == "not computed" for row in checks),
        },
        "rules": analyses.rule_lines(tables),
    }

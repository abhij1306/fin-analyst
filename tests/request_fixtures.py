"""A small synthetic data folder for SPEC-22 items 14 and 15 (made-up names): company acme with an
open engagement for FY24 and FY25 and the stub FY26-YTD-SEP, and helpers that put rows straight in
the tables the request list, the tax readings and the headcount views read."""

from datetime import date
from pathlib import Path
from typing import Any

from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path

STUB = "FY26-YTD-SEP"
SPANS = {
    "FY24": (date(2023, 4, 1), date(2024, 3, 31)),
    "FY25": (date(2024, 4, 1), date(2025, 3, 31)),
    STUB: (date(2025, 4, 1), date(2025, 9, 30)),
}


def make_root(folder: Path) -> Path:
    root = folder / "data"
    root.mkdir()
    write_default_config(root)
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    ensure_database(audit_db_path(root), "audit")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, status, "
            "opened_run_id, opened_at) VALUES ('FY24,FY25', 100000, ?, ?, ?, 'open', 'r0', ?)",
            [STUB, *SPANS[STUB], utcnow()],
        )
    return root


def execute(root: Path, sql: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme"), write=True) as con:
        return con.execute(sql, args or []).fetchall()


def source(root: Path, kind: str, period: str, name: str) -> int:
    """A loaded source file of the engagement; its file_id."""
    start, end = SPANS[period]
    [(file_id,)] = execute(
        root,
        "INSERT INTO source_files (engagement_id, kind, file_name, sha256, archive_path, period, "
        "period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES (1, ?, ?, "
        "?, 'x', ?, ?, ?, 'audited', 'p', 'loaded', 'r0', now()) RETURNING file_id",
        [kind, name, name, period, start, end],
    )
    return file_id


def staff(
    root: Path, file_id: int, as_on: date, rows: list[tuple[str, date | None, date | None, Any]]
) -> None:
    """Payroll lines: (code, joined, resigned, ctc); the name is the code's EMP token."""
    for n, (code, joined, resigned, ctc) in enumerate(rows, start=4):
        execute(
            root,
            "INSERT INTO payroll_lines (file_id, sheet, \"row\", snapshot_date, employee_name, "
            "employee_code, designation, department, vertical, joining_date, resign_date, ctc, "
            "run_id) VALUES (?, 'Employee Master', ?, ?, ?, ?, 'Engineer', ?, 'Products', ?, ?, "
            "?, 'r0')",
            [file_id, n, as_on, f"EMP-{code}", f"ECODE-{code}",
             "Technology" if n % 2 else None, joined, resigned, ctc],
        )  # fmt: skip


def disclosure(root: Path, kind: str, period: str, **fields: Any) -> None:
    """A reading row on its own disclosure file."""
    [(file_id,)] = execute(
        root,
        "INSERT INTO disclosure_files (engagement_id, file_name, sha256, reading_name, run_id, "
        "loaded_at) VALUES (1, ?, ?, 'r.csv', 'r0', now()) RETURNING file_id",
        [f"{kind}_{period}.pdf", f"{kind}{period}{len(fields)}{sorted(fields.items())}"],
    )
    names = ["kind", "period", "nature", "page", *fields]
    execute(
        root,
        f"INSERT INTO disclosures (engagement_id, file_id, {', '.join(names)}, read_by, run_id, "
        f"created_at) VALUES (1, ?, {', '.join('?' for _ in names)}, 'ai:claude', 'r0', now())",
        [file_id, kind, period, "as read", 1, *fields.values()],
    )

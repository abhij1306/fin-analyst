"""The preview of a source file read with a draft profile (`fin profile propose`, SPEC-23 row 1):
what the load stores, taken inside the load's transaction before it is rolled back
(`fin.diligence.sources`, `fin.diligence.bank` with `dry`).

It shows each printed column header and the field it goes to, the headers no field takes, the
period, the unit and where it came from, the first rows as stored (masked as the load masks them),
and the load's own tie-out checks: the findings it recorded on the file (a trial balance's group
totals and debits against credits, a Ledger Vouchers block that does not add up, a bank statement
that does not tie, a register's swapped date, ...) and the lines it prints. A wrong column shows
as a total that does not tie.
"""

from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.loading import Read

Headers = tuple[tuple[str, str | None], ...]
FIRST_ROWS = 5
ROWS = {
    "trial_balance": "SELECT * FROM trial_balance WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "ledger_vouchers": "SELECT * FROM ledger_entries WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "registers": "SELECT * FROM register_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "payroll": "SELECT * FROM payroll_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "orderbook": "SELECT * FROM orderbook_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "fixed_assets": "SELECT * FROM fixed_asset_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "stock": "SELECT * FROM stock_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "gstr1": "SELECT * FROM gst_returns WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "gstr3b": "SELECT * FROM gst_returns WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "gstr2b": "SELECT * FROM gstr2b_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
    "bank": "SELECT * FROM bank_lines WHERE file_id = ? ORDER BY rowid LIMIT 5",
}
HIDDEN = ("file_id", "run_id")


def collect(
    con: duckdb.DuckDBPyConnection,
    file: dict[str, Any],
    read: Read,
    headers: Headers,
    lines: list[str],
) -> dict[str, Any]:
    """The preview of the file the open transaction loaded (`file`: its source_files row)."""
    file_id = file["file_id"]
    first = [
        {k: v for k, v in row.items() if k not in HIDDEN}
        for row in fetch_dicts(con, ROWS[file["kind"]], [file_id])
    ]
    checks = fetch_dicts(
        con,
        "SELECT check_name, finding FROM findings WHERE file_id = ? ORDER BY finding_id",
        [file_id],
    )
    return {
        "file": file["file_name"],
        "kind": file["kind"],
        "profile": read.profile.name,
        "sha256": read.profile.sha256,
        "headers": [{"header": text, "field": field} for text, field in headers],
        "unmapped": [text for text, field in headers if field is None],
        "period": file["period"],
        "basis": file["basis"],
        "first_date": file["period_start"],
        "last_date": file["period_end"],
        "unit": read.profile.unit,
        "unit_from": read.unit_from,
        "first_rows": first,
        "checks": checks,
        "lines": lines,
    }

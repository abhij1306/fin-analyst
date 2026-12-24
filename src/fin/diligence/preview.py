"""The preview of a source file read with a draft profile (`fin profile propose`, SPEC-23 row 1):
what the load stores, taken inside the load's transaction before it is rolled back
(`fin.diligence.sources`, `fin.diligence.bank` with `dry`).

It shows each printed column header and the field it goes to, the headers no field takes, the
period, the unit and where it came from, the row count and totals, the first rows as stored (masked
as the load masks them),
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
TOTALS = {
    "trial_balance": "SELECT count(*) AS ledgers, sum(closing_debit) AS debit, sum(closing_credit) "
    "AS credit FROM trial_balance WHERE file_id = ? AND row_type = 'ledger'",
    "ledger_vouchers": "SELECT count(*) AS lines, count(DISTINCT ledger) AS ledgers, sum(debit) AS "
    "debit, sum(credit) AS credit FROM ledger_entries WHERE file_id = ?",
    "registers": "SELECT count(*) AS lines, sum(amount_inr) AS amount_inr FROM register_lines "
    "WHERE file_id = ?",
    "payroll": "SELECT count(*) AS employees, sum(gross_salary) AS gross_salary FROM payroll_lines "
    "WHERE file_id = ?",
    "orderbook": "SELECT count(*) AS orders, sum(value) FILTER (WHERE currency = 'INR') AS "
    "value_inr, count(*) FILTER (WHERE currency <> 'INR') AS orders_in_other_currencies FROM "
    "orderbook_lines WHERE file_id = ?",
    "fixed_assets": "SELECT count(*) AS assets, sum(opening_cost) AS opening_cost, sum(additions) "
    "AS additions, sum(depreciation) AS depreciation FROM fixed_asset_lines WHERE file_id = ?",
    "stock": "SELECT count(*) AS items, sum(closing_value) AS closing_value FROM stock_lines WHERE "
    "file_id = ?",
    "gstr1": "SELECT count(*) AS months, sum(taxable_value) AS taxable_value FROM gst_returns "
    "WHERE file_id = ?",
    "gstr2b": "SELECT count(*) FILTER (document_type <> 'supplier total') AS documents, "
    "count(DISTINCT vendor) AS suppliers, sum(taxable_value) AS taxable_value FROM gstr2b_lines "
    "WHERE file_id = ?",
    "bank": "SELECT count(*) AS lines, sum(debit) AS debit, sum(credit) AS credit FROM bank_lines "
    "WHERE file_id = ?",
}
TOTALS["gstr3b"] = TOTALS["gstr1"]
MAY_BE_BLANK = {
    "payroll": ("payroll_lines", ("gross_salary",)),
    "fixed_assets": ("fixed_asset_lines", ("opening_cost", "additions", "depreciation")),
    "stock": ("stock_lines", ("closing_value",)),
    "gstr1": ("gst_returns", ("taxable_value",)),
    "gstr3b": ("gst_returns", ("taxable_value",)),
}
"""The figures a row may lack: a total of the others says how many rows do."""
HIDDEN = ("file_id", "run_id")


def _totals(con: duckdb.DuckDBPyConnection, kind: str, file_id: int) -> dict[str, Any]:
    totals = fetch_dicts(con, TOTALS[kind], [file_id])[0]
    table, columns = MAY_BE_BLANK.get(kind, ("", ()))
    for column in columns:
        [(blank,)] = con.execute(
            f"SELECT count(*) - count({column}) FROM {table} WHERE file_id = ?",  # noqa: S608
            [file_id],
        ).fetchall()
        if blank and totals[column] is not None:
            totals[f"rows_with_no_{column}"] = blank
    return totals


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
        "totals": _totals(con, file["kind"], file_id),
        "first_rows": first,
        "checks": checks,
        "lines": lines,
    }

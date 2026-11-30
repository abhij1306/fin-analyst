"""payroll_vs_gl (docs/product.md D4): the payroll snapshot vs employee expense in the books.

Left is the payroll snapshot's annual cost to company (CTC) added up over its employees (gross
salary when no row has a CTC); right is the Ledger Vouchers' movement (debit - credit) of the
ledgers confirmed to employee expense, for the annual period the snapshot date falls in.
difference = payroll - books. One line, level 'payroll', key the period. The snapshot lists who
is on the payroll at its date, so a leaver earlier in the year or a mid-year joiner is a real
difference: the line is a question for the accountant, not an error of fin's. An employee with no
CTC (or gross, when that is the measure) makes the payroll figure unknown: the line is
not_reconciled, naming the rows, never compared as if the blank were 0; so is a file with no
employee row (loading refuses one, E821). The stub has no
annual payroll comparison. The user must have confirmed the file's unit is annual (E840 otherwise).
"""

from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.db.rows import fetch_one
from fin.reconcile.base import (
    ZERO,
    Computed,
    books_entries,
    loaded_file,
    make_line,
    require_file,
    rows_text,
    unconfirmed_blocks,
)

NAME = "payroll_vs_gl"
ACCOUNTS = ("employee_expense",)


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    eid = engagement["engagement_id"]
    return (
        period in engagement["periods"].split(",")
        and loaded_file(con, eid, "ledger_vouchers", period) is not None
        and fetch_one(
            con,
            "SELECT count(*) FROM source_files s JOIN payroll_units u USING (file_id) "
            "WHERE s.engagement_id = ? AND s.kind = 'payroll' AND s.period = ? "
            "AND s.status = 'loaded' AND u.unit = 'annual'",
            [eid, period],
        )[0]
        > 0
    )


def payroll_vs_gl(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """The payroll snapshot vs employee expense for the annual period. E840 when the period is the
    stub, a file is not loaded, the unit is not confirmed annual or no ledger is confirmed to
    employee expense."""
    eid = engagement["engagement_id"]
    if period not in engagement["periods"].split(","):
        raise ReconCannotRun(
            f"{period} is not an annual period of {company}'s open engagement; payroll_vs_gl is "
            "annual. Nothing recorded"
        )
    payroll = require_file(con, company, eid, "payroll", period, "payroll snapshot")
    voucher = require_file(con, company, eid, "ledger_vouchers", period, "Ledger Vouchers")
    unit = con.execute("SELECT unit FROM payroll_units WHERE file_id = ?", [payroll[0]]).fetchone()
    if unit is None or unit[0] != "annual":
        raise ReconCannotRun(
            f"{company} {period}: the payroll file {payroll[1]} is not confirmed annual "
            f"(`fin payroll confirm-unit {company} {payroll[1]} --annual`, when the user says "
            "so); nothing recorded"
        )
    rows = con.execute(
        'SELECT sheet, "row", gross_salary, ctc FROM payroll_lines WHERE file_id = ? '
        'ORDER BY sheet, "row"',
        [payroll[0]],
    ).fetchall()
    use_ctc = any(row[3] is not None for row in rows)
    column = 3 if use_ctc else 2
    blank = [r for r in rows if r[column] is None]
    total = None if blank or not rows else sum((Decimal(r[column]) for r in rows), ZERO)
    entries = books_entries(con, company, period, voucher[0], ACCOUNTS, "employee expense")
    books = sum((e[5] - e[6] for e in entries), ZERO)
    measure = "CTC" if use_ctc else "gross salary"
    note = (
        f"the payroll snapshot's annual {measure} for {len(rows)} employees "
        "(a snapshot at its date: it omits earlier leavers) vs the debit less credit of "
        "the employee expense ledgers"
    )
    if not rows:
        note = f"not compared: the payroll file {payroll[1]} has no employee row; {note}"
    if blank:
        refs = rows_text([(payroll[1], r[0], r[1]) for r in blank])
        note = (
            f"not compared: {len(blank)} employees have no {measure} in the file ({refs}), so "
            f"the payroll figure is unknown; {note}"
        )
    return Computed(
        [
            make_line(
                "payroll",
                period,
                total,
                books,
                rows_text([(payroll[1], r[0], r[1]) for r in rows]),
                rows_text([(voucher[1], e[0], e[1]) for e in entries]),
                kind="not_reconciled" if total is None else None,
                note=note,
            )
        ],
        payroll[0],
        voucher[0],
        unconfirmed_blocks(con, voucher[0]),
    )

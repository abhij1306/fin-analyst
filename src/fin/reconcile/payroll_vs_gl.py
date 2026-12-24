"""payroll_vs_gl (docs/product.md D4): the payroll snapshot vs employee expense in the books.

Left is the payroll file's cost to company (CTC) added up over its employees (gross salary when no
row has a CTC) for the period; right is the Ledger Vouchers' movement (debit - credit) of the
ledgers confirmed to employee expense that the measure can hold. Gross pay is compared with the
salary ledgers (by name: salary, wages, stipend); the others (provident fund, bonus, gratuity,
overtime, welfare) are named in the note with their amounts, not compared. Directors' pay is
compared only when the file lists a director. With no ledger named as a salary every employee
expense ledger is compared. difference = payroll - books. One line, level 'payroll', key the
period. The snapshot lists who is on the payroll at its date, so a leaver earlier in the year or a
mid-year joiner is a real difference: the line is a question for the accountant, not an error of
fin's. An employee with no CTC (or gross, when that is the measure) makes the payroll figure
unknown: the line is not_reconciled, naming the rows, never compared as if the blank were 0; so is
a file with no employee row (it loads with a finding). The user must have confirmed the file's
unit: annual for a year, the total of the stub's months for the stub (E840 otherwise).
"""

import re
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.diligence.engagement import rupees
from fin.diligence.payroll import covers_stub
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
DIRECTOR = re.compile(r"\bdirectors?\b", re.IGNORECASE)
ON_BOARD = re.compile(
    r"(directors?|.*\b(managing|whole[- ]?time|executive) director)(\s*[-\u2013,/(&].*)?",
    re.IGNORECASE,
)
SALARY = re.compile(r"\b(salar(y|ies)|wages?|stipends?|payroll)\b", re.IGNORECASE)
NOT_PAY = re.compile(r"\b(provident|pf|epf|esi|esic|gratuity|bonus|over[- ]?time)\b", re.IGNORECASE)


def _covers(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, file_id: int
) -> bool:
    """Whether the user confirmed that the file's amounts are the period's."""
    row = con.execute(
        "SELECT unit, months FROM payroll_units WHERE file_id = ?", [file_id]
    ).fetchone()
    if row is None:
        return False
    if period == engagement.get("stub"):
        return covers_stub(engagement, period, row[1])
    return row[0] == "annual"


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    eid = engagement["engagement_id"]
    payroll = loaded_file(con, eid, "payroll", period)
    return (
        payroll is not None
        and loaded_file(con, eid, "ledger_vouchers", period) is not None
        and _covers(con, engagement, period, payroll[0])
    )


def _compared(
    con: duckdb.DuckDBPyConnection, file_id: int, ledgers: list[str], use_ctc: bool
) -> list[str]:
    """The employee expense ledgers whose cost the payroll file's measure holds."""
    listed = con.execute(
        "SELECT DISTINCT unnest([designation, department]) FROM payroll_lines WHERE file_id = ?",
        [file_id],
    ).fetchall()
    directors = any(text and ON_BOARD.fullmatch(text.strip()) for (text,) in listed)
    held = ledgers if use_ctc else [x for x in ledgers if not NOT_PAY.search(x)]
    staff = [x for x in held if not DIRECTOR.search(x) and (use_ctc or SALARY.search(x))]
    if not staff:
        return ledgers
    return [x for x in held if x in staff or (directors and DIRECTOR.search(x))]


def _left_out(entries: list[Any], compared: list[str]) -> str:
    """'not in payroll, so not compared: Bonus ₹..; Gratuity ₹..' for the note."""
    amounts: dict[str, Decimal] = {}
    for entry in entries:
        if entry[8] not in compared:
            amounts[entry[8]] = amounts.get(entry[8], ZERO) + entry[5] - entry[6]
    if not amounts:
        return ""
    named = ", ".join(f"{k} {rupees(v)}" for k, v in sorted(amounts.items()))
    return f"; not in the payroll figure, so not compared: {named}"


def payroll_vs_gl(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """The payroll snapshot vs employee expense for the period. E840 when a file is not loaded, the
    amounts are not confirmed to be the period's or no ledger is confirmed to employee expense."""
    eid = engagement["engagement_id"]
    payroll = require_file(con, company, eid, "payroll", period, "payroll snapshot")
    voucher = require_file(con, company, eid, "ledger_vouchers", period, "Ledger Vouchers")
    if not _covers(con, engagement, period, payroll[0]):
        what, flag = ("annual", "--annual")
        if period == engagement.get("stub"):
            what, flag = (f"the total of {period}'s months", "--months <n>")
        raise ReconCannotRun(
            f"{company} {period}: the payroll file {payroll[1]} is not confirmed {what} "
            f"(`fin payroll confirm-unit {company} {payroll[1]} {flag}`, when the user says "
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
    every = books_entries(con, company, period, voucher[0], ACCOUNTS, "employee expense")
    compared = _compared(con, payroll[0], sorted({e[8] for e in every}), use_ctc)
    entries = [e for e in every if e[8] in compared]
    books = sum((e[5] - e[6] for e in entries), ZERO)
    measure = "CTC" if use_ctc else "gross salary"
    note = (
        f"{measure} of {len(rows)} employees (a snapshot at its date: it omits earlier leavers) "
        f"vs the debit less credit of {', '.join(compared) or 'the employee expense ledgers'}"
        + _left_out(every, compared)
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

"""customer_collections at a period end (DI-1, second test round): an invoice counts in the period
of its date, so "invoiced" for a period is the register total of the invoices dated in it, and the
open amount and ageing at a period end are the invoices dated up to that day and unpaid at that
day, even when a later period's bank statement pays them. The answer key's data is that of
tests/unit/test_diligence_bank_match.py, with a stub whose statement pays INV-1008 in April."""

from decimal import Decimal as D
from pathlib import Path

from fin.audit.logger import Run
from fin.db.conn import connect
from fin.paths import company_db_path
from fin.reconcile import run_new
from tests.unit.test_diligence_bank_match import build

STUB_BANK = 10
COLUMNS = (
    "invoiced_inr, received_inr, partly_paid_inr, open_inr, not_due_inr, overdue_1_30_inr, "
    "overdue_61_90_inr, overdue_over_90_inr"
)


def with_stub(root: Path) -> Path:
    """A stub FY26-YTD-SEP with its own statement: INV-1008 (CUST-0006, 20 Mar 2025) paid 15 Apr."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE engagement SET stub = 'FY26-YTD-SEP', stub_start = DATE '2025-04-01', "
            "stub_end = DATE '2025-09-30'"
        )
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (?, 1, 'bank', 'stub_bank.xlsx', 'sha10', 'x', 'FY26-YTD-SEP', "
            "DATE '2025-04-01', DATE '2025-09-30', 'unaudited', 'p', 'loaded', 'r0', now())",
            [STUB_BANK],
        )
        con.execute(
            'INSERT INTO bank_lines (file_id, sheet, page, "row", bank, account, currency, '
            "txn_date, period, remarks, reference, debit, credit, balance, run_id) VALUES (?, 'S', "
            "NULL, 2, 'axis', '111', 'INR', DATE '2025-04-15', 'FY26-YTD-SEP', "
            "'NEFT INV-1008 Peepal Labs', NULL, 0, "
            "150000, NULL, 'r0')",
            [STUB_BANK],
        )
    return root


def collections(root: Path) -> dict[str, tuple[D, ...]]:
    run_new(Run("t", {}, root), "acme", "bank_vs_invoices", None)
    with connect(company_db_path(root, "acme")) as con:
        rows = con.execute(
            f"SELECT period, {COLUMNS} FROM customer_collections WHERE customer = 'CUST-0006'"
        ).fetchall()
    return {row[0]: tuple(row[1:]) for row in rows}


def test_an_invoice_paid_after_the_period_end_is_invoiced_and_open_in_its_own_period(
    tmp_path: Path,
) -> None:
    """FY25: both invoices are dated in it and unpaid at 31 Mar 2025; INV-1008 is not yet due
    (30-day terms) and INV-1007 is 90 days past due. The stub: nothing invoiced in it; INV-1007
    is still unpaid at 30 Sep 2025, so it is open and aged at the stub's end; INV-1008 was paid on
    15 Apr 2025, so it is not."""
    got = collections(with_stub(build(tmp_path / "data")))

    assert got["FY25"] == (D(450000), D(0), D(0), D(450000), D(150000), D(0), D(300000), D(0))
    assert got["FY26-YTD-SEP"] == (D(0), D(0), D(0), D(300000), D(0), D(0), D(0), D(300000))


def test_invoiced_for_a_period_equals_the_register_total_of_that_period(tmp_path: Path) -> None:
    root = with_stub(build(tmp_path / "data"))
    run_new(Run("t", {}, root), "acme", "bank_vs_invoices", None)
    with connect(company_db_path(root, "acme")) as con:
        shown = con.execute(
            "SELECT sum(invoiced_inr) FROM customer_collections WHERE period = 'FY25'"
        ).fetchone()
        register = con.execute(
            "SELECT sum(amount_inr) FROM register_lines WHERE kind = 'sales' "
            "AND invoice_date BETWEEN DATE '2024-04-01' AND DATE '2025-03-31'"
        ).fetchone()
    assert shown == register

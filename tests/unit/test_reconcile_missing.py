"""Missing is not zero in the reconciliations: a line with an unknown side has no difference, a
zero on one side only is not a match, and a bank total with no confirmed cash or bank ledger is not
compared with a trial balance of zero. A blank CTC or return figure is unknown and not compared,
and a working capital component with no confirmed ledger is missing, not zero."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import duckdb
import pytest

from fin.fdd import gst as gst_returns
from fin.reconcile import gst
from fin.reconcile.bank_tb import NAME, bank_vs_tb
from fin.reconcile.base import kind_of, make_line, needs_query
from fin.reconcile.format import format_result
from fin.reconcile.gl_vs_tb import Side, _reopened, gl_vs_tb
from fin.reconcile.gst import gstr1_vs_sales_register
from fin.reconcile.payroll_vs_gl import payroll_vs_gl

D = Decimal
THRESHOLD = D("100000")
UNIT = SimpleNamespace(unit=1)
ENGAGEMENT = {
    "engagement_id": 1,
    "periods": "FY25",
}


def source(con: duckdb.DuckDBPyConnection, file_id: int, kind: str, name: str) -> None:
    con.execute(
        "INSERT INTO source_files VALUES (?, 1, ?, ?, 'x', 'a', 'FY25', '2024-04-01', "
        "'2025-03-31', 'audited', 'p', 'loaded', NULL, 'r', now(), NULL, NULL)",
        [file_id, kind, name],
    )


def confirm(con: duckdb.DuckDBPyConnection, ledger: str, account: str, statement: str) -> None:
    con.execute(
        "INSERT INTO ledger_accounts (ledger, status, account, statement, side, run_id, "
        "changed_at) VALUES (?, 'confirmed', ?, ?, -1, 'r', now())",
        [ledger, account, statement],
    )


def test_a_zero_on_one_side_only_is_not_a_match() -> None:
    assert kind_of(D(0), None) == "left_only"
    assert kind_of(None, D(0)) == "right_only"
    assert kind_of(None, None) == "not_reconciled"
    assert kind_of(D(0), D(0)) == "matched"
    assert kind_of(D(5), D(5)) == "matched"
    assert kind_of(D(5), D(4)) == "difference"


def test_a_line_with_an_unknown_side_has_no_difference() -> None:
    unknown = make_line("ledger", "Bank", D(500), None, "lv.xlsx LV!2", None, kind="not_reconciled")
    blank = make_line("ledger", "Mystery", None, None, None, None, kind="unmapped")
    only = make_line("invoice", "INV-1", D(700), None, "reg.xlsx Sales!2", None)

    assert (unknown["kind"], unknown["left_amount"], unknown["difference"]) == (
        "not_reconciled",
        D(500),
        None,
    )
    assert blank["difference"] is None
    assert (only["kind"], only["difference"]) == ("left_only", D(700))
    assert needs_query({**unknown, "kind": "difference"}, THRESHOLD) is False


def test_a_difference_needs_a_query_from_the_threshold_up() -> None:
    line = {"level": "invoice", "kind": "difference", "difference": THRESHOLD}
    assert needs_query(line, THRESHOLD) is True
    assert needs_query({**line, "difference": -THRESHOLD}, THRESHOLD) is True
    assert needs_query({**line, "difference": THRESHOLD - D("0.01")}, THRESHOLD) is False
    assert needs_query({**line, "kind": "not_reconciled"}, THRESHOLD) is False


def test_a_zero_ledger_on_one_side_only_is_not_matched(company: duckdb.DuckDBPyConnection) -> None:
    source(company, 1, "trial_balance", "tb.xlsx")
    source(company, 2, "ledger_vouchers", "lv.xlsx")
    company.execute(
        "INSERT INTO trial_balance VALUES (1, 'TB', 2, 'FY25', 'ledger', NULL, NULL, "
        "'Nil Expense', 0, 0, 'r', NULL, NULL)"
    )
    company.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', 4, 'Nil Fee', '2024-06-30', NULL, 'Journal', "
        "'JV/0', 0, 0, 'r', NULL, NULL)"
    )
    confirm(company, "Nil Expense", "other_expenses", "profit_and_loss")
    confirm(company, "Nil Fee", "other_expenses", "profit_and_loss")

    lines = {x["key"]: x for x in gl_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines}

    assert [
        (k, x["kind"], x["left_amount"], x["right_amount"], x["difference"])
        for k, x in sorted(lines.items())
    ] == [
        ("Nil Expense", "right_only", None, D(0), D(0)),
        ("Nil Fee", "left_only", D(0), None, D(0)),
    ]


def test_a_balance_sheet_ledger_with_no_prior_trial_balance_has_no_difference(
    company: duckdb.DuckDBPyConnection,
) -> None:
    source(company, 1, "trial_balance", "tb.xlsx")
    source(company, 2, "ledger_vouchers", "lv.xlsx")
    company.execute(
        "INSERT INTO trial_balance VALUES (1, 'TB', 2, 'FY25', 'ledger', NULL, NULL, "
        "'Axis Bank', 900, 0, 'r', NULL, NULL)"
    )
    company.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', 4, 'Axis Bank', '2024-06-30', NULL, "
        "'Receipt', 'R/1', 900, 0, 'r', NULL, NULL)"
    )
    confirm(company, "Axis Bank", "cash_and_bank_balances", "balance_sheet")

    [line] = gl_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines

    assert (line["kind"], line["left_amount"], line["right_amount"], line["difference"]) == (
        "not_reconciled",
        D(900),
        None,
        None,
    )


def test_an_opening_balance_that_could_not_be_read_is_not_nil(
    company: duckdb.DuckDBPyConnection,
) -> None:
    source(company, 1, "trial_balance", "tb.xlsx")
    source(company, 2, "ledger_vouchers", "lv.xlsx")
    for row, (ledger, opening) in enumerate((("Axis Bank", None), ("Capital", 0)), start=2):
        company.execute(
            "INSERT INTO trial_balance VALUES (1, 'TB', ?, 'FY25', 'ledger', NULL, NULL, ?, 900, "
            "0, 'r', ?, ?)",
            [row, ledger, opening, opening],
        )
        confirm(company, ledger, "cash_and_bank_balances", "balance_sheet")

    lines = {x["key"]: x for x in gl_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines}

    assert (lines["Axis Bank"]["kind"], lines["Axis Bank"]["difference"]) == (
        "not_reconciled",
        None,
    )
    assert lines["Capital"]["right_amount"] == D(900)


def test_openings_that_moved_between_two_ledgers_are_a_difference() -> None:
    filed = {"A": Side(D(10), present=True), "B": Side(D(0), present=True)}
    prior = {"A": Side(D(0), present=True), "B": Side(D(10), present=True)}
    mapping = dict.fromkeys("AB", ("trade_receivables", "balance_sheet"))

    [line] = _reopened(filed, prior, mapping)

    assert (line["kind"], line["difference"]) == ("difference", D(0))


def bank_statement(con: duckdb.DuckDBPyConnection) -> None:
    source(con, 1, "bank", "bank.xlsx")
    source(con, 2, "trial_balance", "tb.xlsx")
    con.execute(
        "INSERT INTO bank_statements (file_id, bank, account, currency, period_start, period_end, "
        "opening_balance, opening_from, closing_balance, closing_from, total_debits, "
        "total_credits, line_count, ties, reader, parse_path, run_id) VALUES (1, 'axis', '111', "
        "'INR', DATE '2025-03-01', DATE '2025-03-31', 0, 'header', 25670000, 'header', 0, "
        "25670000, 1, true, 'excel', NULL, 'r')"
    )
    con.execute(
        "INSERT INTO trial_balance VALUES (2, 'TB', 2, 'FY25', 'ledger', NULL, NULL, 'Sales', "
        "0, 1000, 'r', NULL, NULL)"
    )
    confirm(con, "Sales", "revenue", "profit_and_loss")


def test_bank_vs_tb_with_no_confirmed_cash_ledger_is_not_compared(
    company: duckdb.DuckDBPyConnection,
) -> None:
    bank_statement(company)

    [line] = bank_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines

    assert (line["kind"], line["left_amount"], line["right_amount"], line["difference"]) == (
        "not_reconciled",
        D("25670000"),
        None,
        None,
    )
    assert line["needs_query"] is False
    assert line["note"] == (
        "no cash or bank ledger of the trial balance is confirmed (`fin map ledgers`): "
        "the books side is unknown"
    )
    text = format_result(
        {"name": NAME, "period": "FY25", "recon_id": 1, "threshold": THRESHOLD, "unmapped": 0,
         "lines": [{**line, "query_id": None, "item_id": 4}]}
    )  # fmt: skip
    assert "[item #4] not_reconciled balance 111" in text
    assert "the books side is unknown" in text


def test_bank_vs_tb_with_a_confirmed_cash_ledger_still_compares(
    company: duckdb.DuckDBPyConnection,
) -> None:
    bank_statement(company)
    company.execute(
        "INSERT INTO trial_balance VALUES (2, 'TB', 3, 'FY25', 'ledger', NULL, NULL, 'Axis', "
        "25000000, 0, 'r', NULL, NULL)"
    )
    confirm(company, "Axis", "cash_and_bank_balances", "balance_sheet")

    [line] = bank_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines

    assert (line["kind"], line["right_amount"], line["difference"], line["needs_query"]) == (
        "difference",
        D("25000000"),
        D("670000"),
        True,
    )


def test_an_order_with_no_rupee_value_is_listed_without_a_difference() -> None:
    line = make_line(
        "order", "SO-9 (CUST-0001)", None, None, "ob.xlsx Orders!4", None, kind="left_only",
        note="no rate for USD",
    )  # fmt: skip
    line.update(item_id=7, needs_query=needs_query(line, THRESHOLD), query_id=None)

    text = format_result(
        {
            "name": "orderbook_vs_register", "period": "FY25", "recon_id": 1,
            "threshold": THRESHOLD, "lines": [line], "unmapped": 0,
        }
    )  # fmt: skip

    assert line["difference"] is None
    assert "difference n/a (no rupee value, listed, not queried)" in text


def test_a_return_month_of_zero_with_nothing_booked_is_matched() -> None:
    row = [("gstr3b.xlsx", "Summary", 4)]
    filed = {date(2024, 4, 1): (D(0), row), date(2024, 6, 1): (D(500), row)}

    booked = {x["key"]: x for x in gst._lines("rcm_liability", filed, {}, "note")}
    other_return = {x["key"]: x for x in gst._lines("rcm", filed, {}, "note", booked=False)}

    assert [(k, x["kind"], x["difference"]) for k, x in booked.items()] == [
        ("2024-04 rcm_liability", "matched", D(0)),
        ("2024-06 rcm_liability", "left_only", D(500)),
    ]
    assert other_return["2024-04 rcm"]["kind"] == "left_only"


def test_a_blank_ctc_makes_the_payroll_figure_unknown(company: duckdb.DuckDBPyConnection) -> None:
    source(company, 1, "payroll", "pay.xlsx")
    source(company, 2, "ledger_vouchers", "lv.xlsx")
    company.execute("INSERT INTO payroll_units VALUES (1, 'annual', 'r', now(), NULL)")
    for row, ctc in ((2, 600000), (3, None)):
        company.execute(
            'INSERT INTO payroll_lines (file_id, sheet, "row", snapshot_date, employee_name, '
            "employee_code, ctc, run_id) VALUES (1, 'Staff', ?, '2025-03-31', 'EMP-0001', 'E1', ?, "
            "'r')",
            [row, ctc],
        )
    company.execute(
        "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
        "VALUES ('Salaries', 'confirmed', 'employee_expense', 'r', now())"
    )
    company.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', 5, 'Salaries', '2024-06-30', NULL, 'Journal', "
        "'JV/1', 600000, 0, 'r', NULL, NULL)"
    )
    engagement = {"engagement_id": 1, "periods": "FY25"}

    [line] = payroll_vs_gl(company, "acme", engagement, "FY25").lines

    assert (line["kind"], line["left_amount"], line["difference"]) == (
        "not_reconciled",
        None,
        None,
    )
    assert line["note"].startswith(
        "not compared: 1 employees have no CTC in the file (pay.xlsx Staff!3)"
    )


def books_and_payroll(
    con: duckdb.DuckDBPyConnection, designation: str | None, ctc: int | None = None
) -> None:
    source(con, 1, "payroll", "pay.xlsx")
    source(con, 2, "ledger_vouchers", "lv.xlsx")
    con.execute("INSERT INTO payroll_units VALUES (1, 'annual', 'r', now(), NULL)")
    con.execute(
        'INSERT INTO payroll_lines (file_id, sheet, "row", snapshot_date, employee_name, '
        "employee_code, designation, gross_salary, ctc, run_id) VALUES (1, 'Staff', 2, "
        "'2025-03-31', 'EMP-0001', 'E1', ?, 600000, ?, 'r')",
        [designation, ctc],
    )
    costs = {"Salaries & Wages": 600000, "Directors' Remuneration": 900000, "Staff Bonus": 50000,
             "Director PF": 7000, "Overtime Wages": 3000}  # fmt: skip
    for row, (ledger, amount) in enumerate(costs.items(), start=5):
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
            "VALUES (?, 'confirmed', 'employee_expense', 'r', now())",
            [ledger],
        )
        con.execute(
            "INSERT INTO ledger_entries VALUES (2, 'LV', ?, ?, '2024-06-30', NULL, 'Journal', "
            "'JV/1', ?, 0, 'r', NULL, NULL)",
            [row, ledger, amount],
        )


@pytest.mark.parametrize(
    ("designation", "ctc", "books", "left_out"),
    [
        ("Associate Director", None, 600000, "Director PF ₹7,000.00, Directors' Remuneration"),
        ("Director (Finance)", None, 1500000, "Director PF ₹7,000.00, Overtime Wages"),
        (
            "Managing Director",
            None,
            1500000,
            "Director PF ₹7,000.00, Overtime Wages ₹3,000.00, Staff Bonus",
        ),
        (None, 640000, 653000, "Director PF ₹7,000.00, Directors' Remuneration"),
    ],
)
def test_payroll_is_compared_with_the_ledgers_it_can_hold(
    company: duckdb.DuckDBPyConnection,
    designation: str | None,
    ctc: int | None,
    books: int,
    left_out: str,
) -> None:
    books_and_payroll(company, designation, ctc)

    [line] = payroll_vs_gl(company, "acme", {"engagement_id": 1, "periods": "FY25"}, "FY25").lines

    assert (line["left_amount"], line["right_amount"]) == (D(ctc or 600000), D(books))
    assert f"so not compared: {left_out}" in line["note"]


def test_a_blank_return_figure_is_unknown_and_not_compared(
    company: duckdb.DuckDBPyConnection,
) -> None:
    assert gst_returns.figure("  ", UNIT, "x") is None  # type: ignore[arg-type]
    source(company, 1, "gstr1", "r1.xlsx")
    source(company, 2, "registers", "reg.xlsx")
    for row, month, value in ((5, "2024-05-01", None), (6, "2024-06-01", 700)):
        company.execute(
            'INSERT INTO gst_returns (file_id, sheet, "row", return_type, period, month, '
            "taxable_value, run_id) VALUES (1, 'GSTR1', ?, 'gstr1', 'FY25', ?, ?, 'r')",
            [row, month, value],
        )
    for row, day in ((2, "2024-05-10"), (3, "2024-06-10")):
        company.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
            "invoice_date, amount_inr, run_id) VALUES (2, 'Sales', ?, 'sales', 'CUST-0001', ?, ?, "
            "700, 'r')",
            [row, f"S-{row}", day],
        )

    lines = gstr1_vs_sales_register(company, "acme", {"engagement_id": 1}, "FY25").lines

    assert [(x["key"], x["kind"], x["left_amount"], x["difference"]) for x in lines] == [
        ("2024-05 taxable_value", "not_reconciled", None, None),
        ("2024-06 taxable_value", "matched", Decimal(700), Decimal(0)),
    ]
    assert lines[0]["note"].startswith(
        "not compared: the figure is blank in the return (r1.xlsx GSTR1!5)"
    )


def test_a_component_with_no_confirmed_ledger_is_missing_not_zero(
    company: duckdb.DuckDBPyConnection,
) -> None:
    company.execute(
        "INSERT INTO engagement (engagement_id, periods, status, opened_run_id, "
        "opened_at) VALUES (1, 'FY25', 'open', 'r', now())"
    )
    source(company, 1, "trial_balance", "tb.xlsx")
    for row, name, account, debit in (
        (2, "Debtors", "trade_receivables", 500),
        (3, "Stock", "inventories", 0),
    ):
        company.execute(
            'INSERT INTO trial_balance (file_id, sheet, "row", period, row_type, ledger, '
            "closing_debit, closing_credit, run_id) "
            "VALUES (1, 'TB', ?, 'FY25', 'ledger', ?, ?, 0, 'r')",
            [row, name, debit],
        )
        company.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, side, run_id, changed_at) "
            "VALUES (?, 'confirmed', ?, 1, 'r', now())",
            [name, account],
        )

    row = company.execute(
        "SELECT trade_receivables, inventories, trade_payables, net_working_capital, "
        "missing_components FROM nwc_year_end"
    ).fetchone()

    assert row == (
        Decimal(500), Decimal(0), None, None,
        "other current assets, trade payables, other current liabilities",
    )  # fmt: skip

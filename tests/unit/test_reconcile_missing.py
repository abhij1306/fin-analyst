"""Missing is not zero in the reconciliations: a line with an unknown side has no difference, a
zero on one side only is not a match, and a bank total with no confirmed cash or bank ledger is not
compared with a trial balance of zero."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import duckdb
import pytest

from fin.db.schema import in_memory
from fin.reconcile import bank, gst
from fin.reconcile.bank import bank_vs_tb
from fin.reconcile.base import kind_of, make_line, needs_query
from fin.reconcile.format import format_result
from fin.reconcile.gl_vs_tb import gl_vs_tb

D = Decimal
THRESHOLD = D("100000")
ENGAGEMENT = {
    "engagement_id": 1,
    "periods": "FY25",
    "fiscal_start_month": 4,
    "query_threshold": THRESHOLD,
}


@pytest.fixture
def company() -> Iterator[duckdb.DuckDBPyConnection]:
    with in_memory("company") as con:
        yield con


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
        "'Nil Expense', 0, 0, 'r')"
    )
    company.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', 4, 'Nil Fee', '2024-06-30', NULL, 'Journal', "
        "'JV/0', 0, 0, 'r')"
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
        "'Axis Bank', 900, 0, 'r')"
    )
    company.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', 4, 'Axis Bank', '2024-06-30', NULL, "
        "'Receipt', 'R/1', 900, 0, 'r')"
    )
    confirm(company, "Axis Bank", "cash_and_bank_balances", "balance_sheet")

    [line] = gl_vs_tb(company, "acme", ENGAGEMENT, "FY25").lines

    assert (line["kind"], line["left_amount"], line["right_amount"], line["difference"]) == (
        "not_reconciled",
        D(900),
        None,
        None,
    )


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
        "0, 1000, 'r')"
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
    text = bank.format_result(
        {"name": bank.TB, "period": "FY25", "recon_id": 1, "threshold": THRESHOLD,
         "lines": [{**line, "query_id": None, "item_id": 4}]}
    )  # fmt: skip
    assert "[item #4] bank" in text
    assert "within" not in text
    assert "trial balance n/a, difference n/a (not_reconciled, listed, not queried)" in text


def test_bank_vs_tb_with_a_confirmed_cash_ledger_still_compares(
    company: duckdb.DuckDBPyConnection,
) -> None:
    bank_statement(company)
    company.execute(
        "INSERT INTO trial_balance VALUES (2, 'TB', 3, 'FY25', 'ledger', NULL, NULL, 'Axis', "
        "25000000, 0, 'r')"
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

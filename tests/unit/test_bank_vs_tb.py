"""bank_vs_tb: each bank account against its own ledger. An overdraft and a term loan are compared
with their borrowings ledger, owed amounts negative, and cash in hand and deposits, which no
statement is of, are named and never compared."""

from decimal import Decimal as D
from typing import Any

import duckdb
import pytest

from fin.diligence.bank_mask import account_ledgers
from fin.reconcile.bank_tb import bank_vs_tb
from tests.unit.test_reconcile_missing import ENGAGEMENT, confirm, source

LEDGERS = (
    ("Northwind Current A/c 4417", "cash", 172),
    ("Northwind CC A/c 0099", "st_borrowings", -709),
    ("Northwind Term Loan 7702", "lt_borrowings", -336),
    ("Cash in Hand", "cash", 3),
    ("Fixed Deposits (Lien)", "other_bank_balances", 220),
)


def statement(
    con: duckdb.DuckDBPyConnection,
    file_id: int,
    account: str,
    balances: tuple[int, ...],
    ties: bool,
) -> None:
    opening, debits, credits_, closing = balances
    source(con, file_id, "bank", f"{account}.xlsx")
    con.execute(
        "INSERT INTO bank_statements (file_id, bank, account, currency, period_start, period_end, "
        "opening_balance, opening_from, closing_balance, closing_from, total_debits, "
        "total_credits, line_count, ties, reader, run_id) VALUES (?, 'n', ?, 'INR', "
        "'2024-04-01', '2025-03-31', ?, 'rows', ?, 'rows', ?, ?, 1, ?, 'excel', 'r')",
        [file_id, account, opening, closing, debits, credits_, ties],
    )
    if not ties:
        con.execute(
            "INSERT INTO findings (file_id, check_name, finding, status, message, run_id, "
            "recorded_at, status_run_id, status_at) VALUES (?, 'bank_tie', 'x', 'accepted', 'x', "
            "'r', now(), 'r', now())",
            [file_id],
        )


@pytest.fixture
def books(company: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    source(company, 9, "trial_balance", "tb.xlsx")
    for row, (ledger, account, net) in enumerate(LEDGERS, start=2):
        company.execute(
            "INSERT INTO trial_balance VALUES (9, 'TB', ?, 'FY25', 'ledger', NULL, NULL, ?, ?, "
            "?, 'r', NULL, NULL)",
            [row, ledger, max(net, 0), max(-net, 0)],
        )
        confirm(company, ledger, account, "balance_sheet")
    return company


def compared(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    return bank_vs_tb(con, "acme", ENGAGEMENT, "FY25").lines


def test_each_account_is_compared_with_its_own_ledger(books: duckdb.DuckDBPyConnection) -> None:
    statement(books, 1, "XX4417", (100, 28, 100, 172), True)
    statement(books, 2, "0099", (-548, 1161, 1000, -709), True)
    statement(books, 3, "XX7702", (408, 0, 72, 336), False)

    *lines, aside = compared(books)

    assert [(x["ledger"], x["kind"], x["left_amount"], x["right_amount"]) for x in lines] == [
        ("Northwind Current A/c 4417", "matched", D(172), D(172)),
        ("Northwind CC A/c 0099", "matched", D(-709), D(-709)),
        ("Northwind Term Loan 7702", "matched", D(-336), D(-336)),
    ]
    assert aside["kind"] == "not_reconciled"
    assert "Cash in Hand ₹3.00; Fixed Deposits (Lien) ₹220.00" in aside["note"]


def test_an_account_no_ledger_is_known_for_asks_the_user(
    books: duckdb.DuckDBPyConnection,
) -> None:
    statement(books, 1, "XX4417", (100, 28, 100, 172), True)
    statement(books, 2, "XX5555", (0, 0, 900000, 900000), True)

    line = compared(books)[1]

    assert (line["kind"], line["right_amount"], line["needs_query"]) == ("left_only", None, True)
    assert '--rule bank_ledgers --value "XX5555=<ledger>"' in line["note"]


def test_the_same_balance_names_the_ledger_when_no_number_does(
    books: duckdb.DuckDBPyConnection,
) -> None:
    statement(books, 1, "XX5555", (100, 28, 100, 172), True)

    [line, _] = compared(books)

    assert (line["ledger"], line["note"]) == (
        "Northwind Current A/c 4417",
        "its ledger: the same balance",
    )


def test_cash_in_hand_with_the_same_balance_is_not_the_accounts_ledger(
    books: duckdb.DuckDBPyConnection,
) -> None:
    statement(books, 1, "XX5555", (1, 0, 2, 3), True)

    [line, *_] = compared(books)

    assert line["ledger"] != "Cash in Hand"


def test_a_ledger_on_two_rows_is_compared_with_their_sum(books: duckdb.DuckDBPyConnection) -> None:
    books.execute(
        'INSERT INTO trial_balance (file_id, sheet, "row", period, row_type, ledger, '
        "closing_debit, closing_credit, run_id) "
        "VALUES (9, 'TB', 9, 'FY25', 'ledger', 'Northwind Current A/c 4417', 28, 0, 'r')"
    )
    statement(books, 1, "XX4417", (100, 0, 100, 200), True)

    line = compared(books)[0]

    assert (line["kind"], line["right_amount"]) == ("matched", D(200))
    assert line["right_source"] == "tb.xlsx TB!2, 9"


def test_two_accounts_with_one_balance_do_not_share_out_its_ledger(
    books: duckdb.DuckDBPyConnection,
) -> None:
    statement(books, 1, "XX5555", (100, 28, 100, 172), True)
    statement(books, 2, "XX6666", (100, 28, 100, 172), True)

    lines = compared(books)[:2]

    assert [x["ledger"] for x in lines] == [None, None]


def test_a_ledger_with_the_digits_of_two_accounts_is_neither_ones(
    books: duckdb.DuckDBPyConnection,
) -> None:
    both, one = "HDFC 991234", "ICICI 1234"

    assert account_ledgers(books, ["991234"], [both]) == {"991234": both}
    assert account_ledgers(books, ["881234", "1234"], [one, both]) == {}


def test_a_bank_ledger_with_no_statement_needs_a_query(books: duckdb.DuckDBPyConnection) -> None:
    more = (
        ("Axis Bank", None, "cash", 100000),
        ("Kotak Bank", None, "cash", 99999),
        ("Factory", "Cash-in-Hand", "cash", 500000),
        ("Cash", None, "cash", 500000),
        ("Lien Fixed Deposit", None, "other_bank_balances", 500000),
        ("Bank Overdraft", None, "st_borrowings", -500000),
        ("EEFC 8888", None, "cash", 500000),
    )
    for row, (ledger, group, account, net) in enumerate(more, start=20):
        books.execute(
            "INSERT INTO trial_balance VALUES (9, 'TB', ?, 'FY25', 'ledger', ?, NULL, ?, ?, "
            "?, 'r', NULL, NULL)",
            [row, group, ledger, max(net, 0), max(-net, 0)],
        )
        confirm(books, ledger, account, "balance_sheet")
    statement(books, 1, "XX4417", (100, 28, 100, 172), True)
    statement(books, 2, "XX8888", (0, 0, 6000, 6000), True)
    books.execute("UPDATE bank_statements SET currency = 'USD', period_end = '2025-02-28' "
                  "WHERE file_id = 2")  # fmt: skip

    found = compared(books)

    [line] = [x for x in found if x["level"] == "ledger"]
    assert (line["key"], line["kind"], line["left_amount"], line["difference"]) == (
        "Axis Bank", "right_only", None, D(-100000),
    )  # fmt: skip
    assert (line["needs_query"], line["right_source"]) == (True, "tb.xlsx TB!20")
    assert not any(x.get("needs_query") for x in found if x is not line)
    [aside] = [x for x in found if x["key"] == "no statement"]
    for ledger, *_ in more[1:]:
        assert ledger in aside["note"]
    assert "Axis Bank" not in aside["note"]

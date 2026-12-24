"""How a register meets the books when the books post it otherwise (`fin.reconcile.postings`): by
the voucher's reference, one voucher for a range of invoices or for a day's, a ledger named with the
register's code, and a posting on a ledger of another account. What stays alone is one line when
there is too much of it to look at line by line."""

from datetime import date
from decimal import Decimal as D
from typing import Any

import duckdb
import pytest

from fin.diligence.mask import Parties
from fin.reconcile import causes, registers
from fin.reconcile.registers import purchase_register_vs_gl, sales_register_vs_gl
from fin.reconcile.tb_queries import _instalments

ENGAGEMENT = {"engagement_id": 1, "periods": "FY25"}
LEDGERS = {
    "Sales - Parts": "revenue",
    "Scrap Sales": "other_income",
    "Steel": "cost_of_materials",
    "Job Work": "other_expenses",
}


@pytest.fixture
def books(company: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    for file_id, kind in ((1, "registers"), (2, "ledger_vouchers")):
        company.execute(
            "INSERT INTO source_files VALUES (?, 1, ?, ?, 'x', 'a', 'FY25', '2024-04-01', "
            "'2025-03-31', 'audited', 'p', 'loaded', NULL, 'r', now(), NULL, NULL)",
            [file_id, kind, f"{kind}.xlsx"],
        )
    for token, kind, name in (("CUST-1", "customer", "orchid"), ("VEND-1", "vendor", "lotus")):
        company.execute(
            "INSERT INTO mask_values (token, kind, real_value, match_key, first_file_id, run_id) "
            "VALUES (?, ?, ?, ?, 1, 'r')",
            [token, kind, name, name],
        )
    for ledger, account in LEDGERS.items():
        company.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
            "VALUES (?, 'confirmed', ?, 'r', now())",
            [ledger, account],
        )
    return company


def bill(
    con: duckdb.DuckDBPyConnection, row: int, number: str, day: date, amount: int, own: str = ""
) -> None:
    """A sale to CUST-1 (code C7), or, with the register's `own` id, a purchase from VEND-1."""
    kind, party, code = ("purchase", "vendor", "V9") if own else ("sales", "customer", "C7")
    token = "VEND-1" if own else "CUST-1"
    con.execute(
        f'INSERT INTO register_lines (file_id, sheet, "row", kind, {party}, {party}_id, '
        "purchase_id, invoice_no, invoice_date, amount_inr, run_id) "
        "VALUES (1, 'R', ?, ?, ?, ?, nullif(?, ''), ?, ?, ?, 'r')",
        [row, kind, token, code, own, number, day, amount],
    )


def entry(
    con: duckdb.DuckDBPyConnection,
    row: int,
    ledger: str,
    amount: int,
    party: str | None,
    said: tuple[str, str, str],
) -> None:
    """A voucher line of 6 April, credit when positive; `said` is its number, reference and
    narration."""
    con.execute(
        "INSERT INTO ledger_entries VALUES (2, 'LV', ?, ?, '2024-04-06', ?, 'Voucher', ?, ?, ?, "
        "'r', ?, ?)",
        [row, ledger, party, said[0], max(-amount, 0), max(amount, 0), said[2], said[1]],
    )


def lines(con: duckdb.DuckDBPyConnection, compute: Any, level: str = "invoice") -> dict[str, Any]:
    found = compute(con, "acme", ENGAGEMENT, "FY25").lines
    return {x["key"]: x for x in found if x["level"] == level}


def test_one_voucher_for_a_printed_range_or_a_days_invoices_is_compared_as_a_sum(
    books: duckdb.DuckDBPyConnection,
) -> None:
    for row, (day, amount) in enumerate(((1, 100), (3, 200), (5, 300), (6, 40), (6, 50)), start=1):
        bill(books, row, f"ZP/{row:03}", date(2024, 4, day), amount)
    party = "Orchid Car Plant [C7]"
    entry(books, 1, "Sales - Parts", 590, party, ("S-1", "ZP/001", "3 invoices ZP/001 to ZP/003"))
    entry(books, 2, "Sales - Parts", 90, party, ("S-2", "", "the day's sales"))

    found = lines(books, sales_register_vs_gl)

    assert {k: (x["kind"], x["left_amount"], x["right_amount"]) for k, x in found.items()} == {
        "S-1": ("difference", D(600), D(590)),
        "S-2": ("matched", D(90), D(90)),
    }
    assert found["S-1"]["note"] == "3 invoices, ZP/001 to ZP/003, in one voucher"
    assert list(lines(books, sales_register_vs_gl, "party")) == ["CUST-1"]


def test_a_reference_finds_the_voucher_on_a_ledger_of_another_account_too(
    books: duckdb.DuckDBPyConnection,
) -> None:
    bill(books, 1, "B/71", date(2024, 4, 2), 1000, own="PV/1")
    bill(books, 2, "B/72", date(2024, 4, 2), 400, own="PV/2")
    for row, (ledger, amount) in enumerate((("Steel", -1000), ("Job Work", -400)), start=1):
        entry(books, row * 2, ledger, amount, None, (f"PU-{row}", f"PV/{row}", ""))
        entry(books, row * 2 + 1, "Lotus Traders [V9]", -amount, None, (f"PU-{row}", "", ""))
    entry(books, 9, "Job Work", -70, None, ("PU-3", "PV/3", ""))

    found = lines(books, purchase_register_vs_gl)

    assert {k: x["kind"] for k, x in found.items()} == {"B/71": "matched", "B/72": "matched"}
    [alone] = lines(books, purchase_register_vs_gl, "account").values()
    assert (alone["left_amount"], alone["right_amount"]) == (D(1400), D(1000))
    assert alone["note"] == "the register also holds what is booked in Job Work ₹400.00"
    [party] = lines(books, purchase_register_vs_gl, "party").values()
    assert (party["key"], party["kind"]) == ("VEND-1", "matched")


def test_a_reference_printed_on_the_party_row_finds_the_voucher(
    books: duckdb.DuckDBPyConnection,
) -> None:
    bill(books, 1, "B/71", date(2024, 4, 2), 1000, own="PV/1")
    entry(books, 1, "Lotus Traders [V9]", 900, None, ("PU-1", "B/71", ""))
    entry(books, 2, "Steel", -900, None, ("PU-1", "", ""))

    found = lines(books, purchase_register_vs_gl)

    assert {k: (x["kind"], x["difference"]) for k, x in found.items()} == {
        "B/71": ("difference", D(100))
    }


def test_more_lines_alone_than_can_be_looked_at_are_one_line(
    books: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    for row in range(1, 5):
        bill(books, row, f"ZP/{row}", date(2024, 4, row), row * 10)
    entry(books, 1, "Sales - Parts", 95, "Someone else", ("S-1", "", ""))
    assert len(lines(books, sales_register_vs_gl)) == 5

    monkeypatch.setattr(registers, "LINES", 3)

    assert lines(books, sales_register_vs_gl) == {}
    [line] = lines(books, sales_register_vs_gl, "total").values()
    assert (line["key"], line["difference"]) == ("not matched line by line", D(5))
    assert line["note"].startswith("4 invoices with no voucher and 1 vouchers with no invoice")


def test_large_lines_stay_and_the_small_ones_are_judged_without_their_signs(
    books: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registers, "LINES", 3)
    for row, amount in enumerate((500000, 60000, 50000), start=1):
        bill(books, row, f"ZP/{row}", date(2024, 4, row), amount)
    for row, amount in enumerate((500000, 60000, 49000), start=1):
        entry(books, row, "Sales - Parts", amount, "Someone else", (f"S-{row}", "", ""))

    kept = lines(books, sales_register_vs_gl)
    [total] = lines(books, sales_register_vs_gl, "total").values()

    assert {k: x["difference"] for k, x in kept.items()} == {"ZP/1": D(500000), "S-1": D(-500000)}
    assert (total["left_amount"], total["right_amount"], total["difference"]) == (
        D(110000), D(109000), D(1000),
    )  # fmt: skip
    assert total["needs_query"]
    books.execute("UPDATE register_lines SET amount_inr = 30000 WHERE amount_inr < 500000")
    books.execute("UPDATE ledger_entries SET credit = 20000 WHERE credit < 500000")
    [total] = lines(books, sales_register_vs_gl, "total").values()
    assert (total["difference"], total["needs_query"]) == (D(20000), False)


def test_a_ledger_is_the_party_of_the_code_at_its_end(books: duckdb.DuckDBPyConnection) -> None:
    bill(books, 1, "ZP/1", date(2024, 4, 1), 10)
    parties = Parties(books)

    named = ["Any Name [C7]", "Orchid (X12)", "Orchid (Pune)", "Any Name [C8]"]

    assert [parties.token(name) for name in named] == ["CUST-1", "CUST-1", None, None]


def test_ledgers_that_alone_make_up_the_reported_difference_are_listed(
    books: duckdb.DuckDBPyConnection,
) -> None:
    filed = {"Scrap Sales": 900, "Interest": 250, "Sales - Parts": 5000, "Incentives": 300}
    for row, (ledger, amount) in enumerate(filed.items(), start=1):
        books.execute(
            "INSERT INTO trial_balance VALUES (1, 'TB', ?, 'FY25', 'ledger', NULL, NULL, ?, 0, ?, "
            "'r', NULL, NULL)",
            [row, ledger, amount],
        )
    for ledger, account in (("Interest", "other_income"), ("Incentives", "revenue")):
        books.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
            "VALUES (?, 'confirmed', ?, 'r', now())",
            [ledger, account],
        )

    found = causes.apart(books, 1, "FY25", D(600))

    assert {x["key"]: x["difference"] for x in found} == {
        "in revenue, not in the register: Incentives": D(-300),
        "in the register, not in revenue: Scrap Sales": D(900),
    }
    assert causes.apart(books, 1, "FY25", D("601.5")) == []
    books.execute("UPDATE trial_balance SET closing_credit = 600 WHERE ledger = 'Interest'")
    books.execute("UPDATE trial_balance SET closing_credit = 600 WHERE ledger = 'Scrap Sales'")
    assert causes.apart(books, 1, "FY25", D(600)) == []


def test_a_loans_regular_instalments_are_said_beside_its_current_part(
    books: duckdb.DuckDBPyConnection,
) -> None:
    books.execute(
        "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
        "VALUES ('Term Loan', 'confirmed', 'lt_borrowings', 'r', now())"
    )
    for month in range(1, 13):
        books.execute(
            "INSERT INTO ledger_entries VALUES (2, 'LV', ?, 'Term Loan', ?, NULL, 'Payment', "
            "'P', 60, 0, 'r', NULL, NULL)",
            [100 + month, date(2024 + (month > 9), (month + 2) % 12 + 1, 5)],
        )
    halves = [
        {"account": "lt_borrowings", "difference": D(240)},
        {"account": "st_borrowings", "difference": D(-240)},
    ]

    said = _instalments(books, 1, "FY25", halves)

    assert "Term Loan ₹60.00 a month) come to ₹720.00 over 12 months" in said
    assert said.endswith("beside the ₹240 shown as the current part.")
    assert _instalments(books, 1, "FY24", halves) == ""


def test_two_named_invoices_that_are_the_posting_are_not_a_range(
    books: duckdb.DuckDBPyConnection,
) -> None:
    for row in range(1, 4):
        bill(books, row, f"ZP/{row}", date(2024, 4, row), row * 100)
    said = ("S-1", "", "against ZP/1 and ZP/3")
    entry(books, 1, "Sales - Parts", 400, "Orchid [C7]", said)

    found = lines(books, sales_register_vs_gl)

    assert {k: x["kind"] for k, x in found.items()} == {"S-1": "matched", "ZP/2": "left_only"}
    assert found["S-1"]["note"] == "2 invoices, ZP/1 and ZP/3, in one voucher"


def test_two_named_invoices_with_another_total_leave_the_one_between_alone(
    books: duckdb.DuckDBPyConnection,
) -> None:
    for row in range(1, 4):
        bill(books, row, f"ZP/{row}", date(2024, 4, row), row * 100)
    said = ("S-1", "", "against ZP/1 and ZP/3")
    entry(books, 1, "Sales - Parts", 390, "Orchid [C7]", said)

    found = lines(books, sales_register_vs_gl)

    assert {k: (x["kind"], x["left_amount"]) for k, x in found.items()} == {
        "S-1": ("difference", D(400)), "ZP/2": ("left_only", D(200)),
    }  # fmt: skip


def test_a_number_used_again_in_another_month_counts_in_each_month(
    books: duckdb.DuckDBPyConnection,
) -> None:
    bill(books, 1, "ZP/1", date(2024, 4, 6), 100)
    bill(books, 2, "ZP/1", date(2024, 5, 6), 250)
    entry(books, 1, "Sales - Parts", 100, "Orchid [C7]", ("ZP/1", "", ""))

    months = lines(books, sales_register_vs_gl, "month")

    assert [x["left_amount"] for x in months.values()] == [D(100), D(250)]


def test_a_voucher_with_two_register_parties_names_neither(
    books: duckdb.DuckDBPyConnection,
) -> None:
    bill(books, 1, "B/71", date(2024, 4, 2), 1000, own="PV/1")
    bill(books, 2, "ZP/1", date(2024, 4, 2), 5)
    entry(books, 1, "Steel", -900, None, ("PU-1", "", ""))
    entry(books, 2, "Lotus Traders [V9]", 500, None, ("PU-1", "", ""))
    entry(books, 3, "Orchid [C7]", 400, None, ("PU-1", "", ""))

    parties = lines(books, purchase_register_vs_gl, "party")

    assert {k: x["right_amount"] for k, x in parties.items()} == {"": D(900), "VEND-1": None}


def test_unmatched_lines_with_equal_totals_do_not_match(
    books: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    bill(books, 1, "ZP/1", date(2024, 4, 1), 40)
    bill(books, 2, "ZP/2", date(2024, 4, 2), 60)
    entry(books, 1, "Sales - Parts", 100, "Someone else", ("S-1", "", ""))
    monkeypatch.setattr(registers, "LINES", 1)

    [line] = lines(books, sales_register_vs_gl, "total").values()

    assert (line["kind"], line["left_amount"], line["right_amount"]) == ("difference", 100, 100)


def test_too_many_sets_of_ledgers_are_not_tried(
    books: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    for row, (ledger, amount) in enumerate((("Scrap Sales", 900), ("Sales - Parts", 300)), start=1):
        books.execute(
            "INSERT INTO trial_balance VALUES (1, 'TB', ?, 'FY25', 'ledger', NULL, NULL, ?, 0, ?, "
            "'r', NULL, NULL)",
            [row, ledger, amount],
        )
    assert len(causes.apart(books, 1, "FY25", D(600))) == 2

    monkeypatch.setattr(causes, "SETS", 0)

    assert causes.apart(books, 1, "FY25", D(600)) == []

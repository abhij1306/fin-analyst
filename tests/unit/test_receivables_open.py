"""Open receivables (db/schema/receivables.sql): a customer's trial balance balance aged on its
newest unpaid invoices; without customer ledgers, receipts that match no invoice pay the customer's
oldest invoices; the total beside the balance sheet's; no receipts and no customer ledgers, no
ageing."""

import shutil
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path

SALES = [
    (2, "INV-1", "CUST-0001", date(2024, 5, 1), 100000),
    (3, "INV-2", "CUST-0001", date(2024, 12, 1), 200000),
    (4, "INV-3", "CUST-0001", date(2025, 3, 1), 300000),
    (5, "INV-4", "CUST-0002", date(2025, 3, 10), 50000),
]


def add_file(con: Any, fid: int, kind: str, name: str) -> None:
    con.execute(
        "INSERT INTO source_files VALUES (?, 1, ?, ?, 'sha', 'a', 'FY25', DATE '2024-04-01', "
        "DATE '2025-03-31', 'audited', 'p', 'loaded', NULL, 'r0', ?, NULL, NULL)",
        [fid, kind, name, utcnow()],
    )


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("receivables") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    ensure_database(company_db_path(data, "acme"), "company")
    with connect(company_db_path(data, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 'open', 'r0', ?)",
            [utcnow()],
        )
        add_file(con, 1, "registers", "reg.xlsx")
        add_file(con, 2, "trial_balance", "tb.xlsx")
        for row, number, customer, day, amount in SALES:
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, invoice_no, customer, '
                "invoice_date, amount_inr, igst, period, run_id) "
                "VALUES (1, 'Sales', ?, 'sales', ?, ?, ?, ?, ?, 'FY25', 'r0')",
                [row, number, customer, day, amount, amount * D("0.18")],
            )
        for token, name in (("CUST-0001", "alder mills"), ("CUST-0002", "birch works")):
            con.execute(
                "INSERT INTO mask_values (token, kind, real_value, match_key, first_file_id, "
                "run_id) VALUES (?, 'customer', ?, ?, 1, 'r0')",
                [token, name, name],
            )
    return data


@pytest.fixture
def con(template: Path, tmp_path: Path) -> Any:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    with connect(company_db_path(data, "acme"), write=True) as con:
        yield con


def books(con: Any, *ledgers: tuple[str, int]) -> None:
    for row, (ledger, balance) in enumerate(ledgers, start=2):
        con.execute(
            "INSERT INTO trial_balance VALUES (2, 'TB', ?, 'FY25', 'ledger', 'Sundry Debtors', "
            "NULL, ?, ?, ?, 'r0', NULL, NULL)",
            [row, ledger, max(balance, 0), max(-balance, 0)],
        )
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, confidence, reason, "
            "run_id, changed_at) VALUES (?, 'confirmed', 'trade_receivables', 1, 'r', 'r0', "
            "now())",
            [ledger],
        )


def bank_run(con: Any, *receipts: tuple[date, str, int]) -> None:
    con.execute(
        "INSERT INTO recon_runs (recon_id, engagement_id, name, period, scope, left_file_id, "
        "threshold, input_hash, unmapped, run_id, created_at, due_days) VALUES "
        "(1, 1, 'bank_vs_invoices', 'FY25', 'standalone', 9, 1, 'h', 0, 'r0', now(), 90)"
    )
    lines = [("invoice", 1, "Sales", r, c, d, n, a) for r, n, c, d, a in SALES]
    lines += [("bank", 9, "B", r, c, d, "RTGS", a) for r, (d, c, a) in enumerate(receipts, 2)]
    for item, (side, fid, sheet, row, party, day, ref, amount) in enumerate(lines, start=1):
        kind = "left_only" if side == "bank" else "right_only"
        con.execute(
            "INSERT INTO recon_items (recon_id, item_no, kind, level, key, difference) "
            "VALUES (1, ?, ?, 'match', 'k', 0)",
            [item, kind],
        )
        con.execute(
            "INSERT INTO recon_match_lines VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, 'INR', ?, ?)",
            [item, side, fid, sheet, row, party, day, ref, amount, amount],
        )


def open_lines(con: Any) -> list[tuple[Any, ...]]:
    return con.execute(
        "SELECT customer, invoice_no, open_inr, bucket FROM receivable_open_lines "
        "ORDER BY customer, invoice_no"
    ).fetchall()


def test_a_customer_balance_is_aged_on_its_newest_invoices(con: Any) -> None:
    books(con, ("Alder  Mills [C01]", 400000), ("Birch Works", -10000), ("Cedar Yard", 70000))
    assert open_lines(con) == [
        ("CUST-0001", "INV-2", D("46000"), "91-180"),
        ("CUST-0001", "INV-3", D("354000"), "0-90"),
        ("Cedar Yard", None, D("70000"), "date not known"),
    ]
    total = con.execute(
        "SELECT open_inr, basis, balance_sheet_inr, difference_inr FROM receivable_provision "
        "WHERE bucket = 'total'"
    ).fetchall()
    assert total == [(D("470000"), "customer balances", D("460000"), D("10000"))]


def test_an_older_balance_is_over_a_year_when_the_register_covers_the_year(con: Any) -> None:
    con.execute("UPDATE register_lines SET invoice_date = DATE '2024-04-20' WHERE \"row\" = 2")
    books(con, ("Alder Mills", 400000), ("Cedar Yard", 70000))
    assert open_lines(con)[-1] == ("Cedar Yard", None, D("70000"), "over 365")


def test_receipts_on_account_pay_the_oldest_invoices(con: Any) -> None:
    books(con, ("Sundry Debtors", 500000))
    bank_run(con, (date(2025, 1, 5), "CUST-0001", 150000), (date(2025, 2, 5), "CUST-0001", 50000))
    assert open_lines(con) == [
        ("CUST-0001", "INV-2", D("154000"), "91-180"),
        ("CUST-0001", "INV-3", D("354000"), "0-90"),
        ("CUST-0002", "INV-4", D("59000"), "0-90"),
    ]
    [row] = con.execute(
        "SELECT invoiced_inr, received_inr, on_account_inr, open_inr FROM customer_collections "
        "WHERE customer = 'CUST-0001'"
    ).fetchall()
    assert row == (D("600000"), D("0"), D("200000"), D("508000"))


def test_a_receipt_matched_in_one_run_is_not_also_on_account_in_another(con: Any) -> None:
    bank_run(con, (date(2025, 3, 20), "CUST-0001", 354000))
    con.execute("UPDATE recon_items SET kind = 'matched' WHERE item_no = 5")
    con.execute("UPDATE recon_match_lines SET item_no = 5 WHERE item_no = 3")
    con.execute(
        "INSERT INTO recon_runs SELECT * REPLACE (2 AS recon_id, 'Q1FY26' AS period) "
        "FROM recon_runs"
    )
    con.execute("INSERT INTO recon_items (recon_id, item_no, kind, level, key, difference) "
                "VALUES (2, 1, 'left_only', 'match', 'k', 0)")  # fmt: skip
    con.execute(
        "INSERT INTO recon_match_lines SELECT * REPLACE (2 AS recon_id, 1 AS item_no) "
        "FROM recon_match_lines WHERE side = 'bank'"
    )
    assert [(line[1], line[2]) for line in open_lines(con)] == [
        ("INV-1", D("118000")), ("INV-2", D("236000")), ("INV-4", D("59000")),
    ]  # fmt: skip


def test_invoices_in_no_bank_run_are_totalled_beside_the_ageing(con: Any) -> None:
    bank_run(con, (date(2025, 1, 5), "CUST-0001", 1))
    con.execute("DELETE FROM recon_match_lines WHERE item_no = 1")
    assert con.execute(
        "SELECT untested_inr FROM receivable_provision WHERE bucket = 'total'"
    ).fetchall() == [(D("118000"),)]


def test_a_customer_first_masked_as_another_kind_is_known(con: Any) -> None:
    con.execute("UPDATE mask_values SET kind = 'employee' WHERE token = 'CUST-0001'")
    books(con, ("Alder Mills", 400000))
    assert {line[0] for line in open_lines(con)} == {"CUST-0001"}


def test_no_receipts_and_no_customer_ledgers_give_no_ageing(con: Any) -> None:
    bank_run(con)
    assert open_lines(con) == []
    got = con.execute(
        "SELECT DISTINCT received_inr, on_account_inr, open_inr FROM customer_collections"
    ).fetchall()
    assert got == [(None, None, None)]


def dollar_match(con: Any, kind: str, *receipts: tuple[date, int]) -> None:
    """INV-3 (300000 Rs, a 4000 dollar invoice with no GST) matched to dollar receipts."""
    con.execute('UPDATE register_lines SET igst = 0 WHERE "row" = 4')
    bank_run(con, (date(2024, 6, 1), "VEND-0001", 1))
    con.execute("UPDATE recon_items SET kind = ? WHERE item_no = 3", [kind])
    con.execute("UPDATE recon_match_lines SET currency = 'USD', amount = 4000 WHERE item_no = 3")
    for row, (day, amount) in enumerate(receipts, start=20):
        con.execute(
            "INSERT INTO recon_match_lines VALUES (1, 3, 'bank', 9, 'B', ?, 'CUST-0001', ?, "
            "'SWIFT', 'USD', ?, NULL)",
            [row, day, amount],
        )


def test_a_dollar_invoice_paid_in_dollars_is_not_open(con: Any) -> None:
    dollar_match(con, "matched", (date(2025, 3, 20), 4000))
    assert "INV-3" not in [line[1] for line in open_lines(con)]


def test_a_dollar_invoice_half_paid_at_the_year_end_is_half_open(con: Any) -> None:
    dollar_match(con, "matched", (date(2025, 3, 20), 2000), (date(2025, 4, 20), 2000))
    assert ("CUST-0001", "INV-3", D("150000"), "0-90") in open_lines(con)


def test_an_old_balance_with_no_invoice_date_is_not_known_never_nil(con: Any) -> None:
    books(con, ("Alder  Mills [C01]", 400000), ("Cedar Yard", 70000))

    assert con.execute(
        "SELECT stale_invoices, stale_open_inr, date_not_known_inr FROM qoe_stale_receivables(3) "
        "WHERE period = 'FY25'"
    ).fetchall() == [(None, None, D("70000"))]

    con.execute("DELETE FROM register_lines")
    [(invoices, amount, unknown, note)] = con.execute(
        "SELECT stale_invoices, stale_open_inr, date_not_known_inr, note "
        "FROM qoe_stale_receivables(3) WHERE period = 'FY25'"
    ).fetchall()
    assert (invoices, amount, unknown) == (None, None, D("470000"))
    assert "no sales register dates the open amount" in note

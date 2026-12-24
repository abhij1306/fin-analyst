"""db/schema/working_capital_checks.sql: borrowing over the year, payments after the year end, a
vendor's prices against the others', input credit not in GSTR-2B, and stock held since before the
period."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest

from fin.db.schema import in_memory


@pytest.fixture
def con() -> Iterator[Any]:
    with in_memory("company") as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 'open', 'r0', now())"
        )
        for fid, kind in ((1, "bank"), (2, "registers"), (3, "gstr2b"), (4, "stock")):
            con.execute(
                "INSERT INTO source_files VALUES (?, 1, ?, 'f' || ?, 'sha', 'a', 'FY25', "
                "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', 'loaded', NULL, 'r0', "
                "now(), NULL, NULL)",
                [fid, kind, fid],
            )
        yield con


def insert(con: Any, table: str, **values: object) -> None:
    names = ", ".join(f'"{name}"' for name in values)
    marks = ", ".join("?" for _ in values)
    con.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(values.values()))


def bank(con: Any, *lines: tuple[date, str, int, int, int], opening: int) -> None:
    debits, credits = sum(x[2] for x in lines), sum(x[3] for x in lines)
    insert(
        con, "bank_statements", file_id=1, bank="b", account="ACCT-0001", currency="INR",
        period_start=date(2024, 4, 1), period_end=date(2025, 3, 31), opening_balance=opening,
        opening_from="rows", closing_balance=lines[-1][4], closing_from="rows",
        total_debits=debits, total_credits=credits, line_count=len(lines), ties=True,
        reader="excel", run_id="r0",
    )  # fmt: skip
    for row, (day, remarks, debit, credit, balance) in enumerate(lines, start=2):
        insert(
            con, "bank_lines", file_id=1, sheet="S", row=row, bank="b", account="ACCT-0001",
            currency="INR", txn_date=day, remarks=remarks, debit=debit, credit=credit,
            balance=balance, run_id="r0",
        )  # fmt: skip


@pytest.mark.parametrize("sign", [1, -1])
def test_borrowing_is_averaged_by_day_whichever_way_the_bank_signs_it(con: Any, sign: int) -> None:
    bank(
        con,
        (date(2025, 3, 22), "PAID", 100, 0, sign * 500),
        (date(2025, 3, 27), "PAID", 400, 0, sign * 900),
        (date(2025, 3, 31), "RECEIVED", 0, 700, sign * 200),
        opening=sign * 400,
    )

    [row] = con.execute(
        "SELECT owed_at_end, average_owed, peak_owed, peak_on FROM bank_borrowings"
    ).fetchall()

    assert row == (D("200.00"), D("630.00"), D("900.00"), date(2025, 3, 27))


def test_an_account_whose_debits_equal_its_credits_owes_nothing(con: Any) -> None:
    bank(
        con,
        (date(2024, 6, 1), "PAID", 300, 0, 700),
        (date(2024, 7, 1), "RECEIVED", 0, 300, 1000),
        opening=1000,
    )

    assert con.execute("SELECT * FROM bank_borrowings").fetchall() == []


def test_a_vendor_paid_after_the_year_end_shows_both_sides(con: Any) -> None:
    con.execute(
        "INSERT INTO mask_values (token, kind, real_value, match_key, first_file_id, run_id) "
        "VALUES ('VEND-0001', 'vendor', 'Alder Mills', 'alder mills', 1, 'r0')"
    )
    bank(
        con,
        (date(2025, 3, 20), "RTGS ALDER  MILLS", 100, 0, 900),
        (date(2025, 4, 2), "RTGS ALDER MILLS", 700, 0, 200),
        (date(2025, 4, 3), "BANK CHARGES", 10, 0, 190),
        opening=1000,
    )

    assert con.execute(
        "SELECT vendor, paid_15_days_before, paid_15_days_after, first_paid_after "
        "FROM payments_after_year_end"
    ).fetchall() == [("VEND-0001", D("100.00"), D("700.00"), date(2025, 4, 2))]


def purchases(con: Any, *lines: tuple[str, str, str, int, int]) -> None:
    for row, (vendor, number, product, quantity, amount) in enumerate(lines, start=2):
        insert(
            con, "register_lines", file_id=2, sheet="P", row=row, kind="purchase", vendor=vendor,
            invoice_no=number, invoice_date=date(2024, 6, 1), product=product, quantity=quantity,
            amount_inr=amount, igst=amount // 10, period="FY25", run_id="r0",
        )  # fmt: skip


def test_a_vendor_is_priced_at_the_other_vendors_rate(con: Any) -> None:
    purchases(
        con,
        ("VEND-0001", "A1", "Forging", 10, 1200),
        ("VEND-0002", "B1", "Forging", 20, 2000),
        ("VEND-0001", "A2", "Only here", 1, 500),
    )

    assert con.execute(
        "SELECT vendor, related, amount, at_other_vendors_rate, difference, difference_share "
        "FROM vendor_prices ORDER BY vendor"
    ).fetchall() == [
        ("VEND-0001", False, D("1200"), D("1000"), D("200"), 0.2),
        ("VEND-0002", False, D("2000"), D("2400"), D("-400"), -0.1667),
    ]


def test_a_booked_invoice_the_supplier_did_not_report_is_counted(con: Any) -> None:
    purchases(con, ("VEND-0001", "A 1", "x", 1, 1000), ("VEND-0001", "A2", "x", 1, 3000))
    insert(
        con, "gstr2b_lines", file_id=3, sheet="B2B", row=7, period="FY25", vendor="VEND-0001",
        invoice_no="a  1", document_type="Invoice", invoice_date=date(2024, 6, 1),
        taxable_value=1000, igst=100, cgst=0, sgst=0, cess=0, run_id="r0",
    )  # fmt: skip

    assert con.execute(
        "SELECT invoices, booked_value, invoices_not_in_2b, value_not_in_2b, gst_not_in_2b "
        "FROM gst_credit_by_supplier"
    ).fetchall() == [(2, D("4000"), 1, D("3000"), D("300"))]


def test_stock_above_the_periods_receipts_is_older_than_the_period(con: Any) -> None:
    for row, inward, outward, closing in ((2, 30, 50, 80), (3, 90, 90, 40)):
        insert(
            con, "stock_lines", file_id=4, sheet="S", row=row, item=f"I{row}", stock_group="g",
            unit_of_measure="NOS", opening_quantity=closing - inward + outward,
            inward_quantity=inward, outward_quantity=outward, closing_quantity=closing,
            closing_value=closing * 10, run_id="r0",
        )  # fmt: skip

    assert con.execute(
        "SELECT item, quantity_from_before, value_from_before FROM stock_age ORDER BY item"
    ).fetchall() == [("I2", D("50"), D("500")), ("I3", D("0"), D("0"))]

"""db/schema/working_capital_checks.sql: borrowing over the year, payments after the year end, a
vendor's prices against the others', input credit not in GSTR-2B, and stock held since before the
period."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest

from fin.db.schema import in_memory
from fin.diligence.stock import _age
from fin.extract.profiles import load_profile
from fin.unread import collecting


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

    assert row == (D("200.00"), D("406.30"), D("900.00"), date(2025, 3, 27))


def test_a_loan_repaid_by_the_first_line_was_owed_until_then(con: Any) -> None:
    bank(con, (date(2024, 4, 11), "RECEIVED", 0, 3650, 0), opening=-3650)

    assert con.execute(
        "SELECT covered_from, covered_to, owed_at_end, average_owed, peak_owed FROM bank_borrowings"
    ).fetchall() == [(date(2024, 4, 1), date(2025, 3, 31), D("0"), D("100.00"), D("3650"))]


def test_an_account_whose_debits_equal_its_credits_owes_nothing(con: Any) -> None:
    bank(
        con,
        (date(2024, 6, 1), "PAID", 300, 0, 700),
        (date(2024, 7, 1), "RECEIVED", 0, 300, 1000),
        opening=1000,
    )

    assert con.execute("SELECT * FROM bank_borrowings").fetchall() == []


def name(con: Any, token: str, kind: str, value: str) -> None:
    insert(
        con, "mask_values", token=token, kind=kind, real_value=value, match_key=value,
        first_file_id=1, run_id="r0",
    )  # fmt: skip


def held_over(con: Any) -> list[tuple[Any, ...]]:
    return con.execute(
        "SELECT vendor, paid_15_days_before, paid_15_days_after, first_paid_after, "
        "note IS NULL FROM payments_after_year_end ORDER BY vendor"
    ).fetchall()


def test_a_vendor_paid_after_the_year_end_shows_both_sides(con: Any) -> None:
    name(con, "VEND-0001", "vendor", "alder mills")
    bank(
        con,
        (date(2025, 3, 20), "RTGS ALDER  MILLS", 100, 0, 900),
        (date(2025, 4, 2), "RTGS/ALDER-MILLS", 700, 0, 200),
        (date(2025, 4, 3), "BANK CHARGES", 10, 0, 190),
        opening=1000,
    )
    con.execute("UPDATE bank_statements SET period_end = DATE '2025-04-30'")

    assert held_over(con) == [("VEND-0001", D("100.00"), D("700.00"), date(2025, 4, 2), True)]


def test_a_side_the_statements_do_not_cover_is_unknown_with_a_note(con: Any) -> None:
    name(con, "VEND-0001", "vendor", "alder mills")
    bank(con, (date(2025, 3, 20), "RTGS ALDER MILLS", 100, 0, 900), opening=1000)

    assert held_over(con) == [("VEND-0001", D("100.00"), None, None, False)]


def test_a_payment_goes_to_the_vendor_named_in_whole_words(con: Any) -> None:
    name(con, "VEND-0001", "vendor", "ram traders")
    name(con, "CUST-0001", "customer", "birch works")
    purchases(con, ("CUST-0001", "A1", "x", 1, 1000))
    bank(
        con,
        (date(2025, 3, 20), "RTGS SHRIRAM TRADERS", 100, 0, 900),
        (date(2025, 3, 21), "RTGS BIRCH WORKS", 300, 0, 600),
        opening=1000,
    )

    assert [row[:2] for row in held_over(con)] == [("CUST-0001", D("300.00"))]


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


def reported(con: Any, number: str) -> None:
    insert(
        con, "gstr2b_lines", file_id=3, sheet="B2B", row=7, period="FY25", vendor="VEND-0001",
        invoice_no=number, document_type="Invoice", invoice_date=date(2024, 6, 1),
        taxable_value=1000, igst=100, cgst=0, sgst=0, cess=0, run_id="r0",
    )  # fmt: skip


def credit(con: Any) -> list[tuple[Any, ...]]:
    return con.execute(
        "SELECT invoices, booked_value, invoices_not_in_2b, value_not_in_2b, gst_not_in_2b, note "
        "FROM gst_credit_by_supplier"
    ).fetchall()


def test_a_booked_invoice_the_supplier_did_not_report_is_counted(con: Any) -> None:
    purchases(con, ("VEND-0001", "A 1", "x", 1, 1000), ("VEND-0001", "A2", "x", 1, 3000))
    reported(con, "a  1")
    con.execute("UPDATE register_lines SET igst = NULL, gst_total = 540 WHERE invoice_no = 'A2'")

    assert credit(con) == [(2, D("4000"), 1, D("3000"), D("540"), None)]


def test_months_with_no_return_and_unknown_gst_are_said(con: Any) -> None:
    purchases(con, *(("VEND-0001", f"A{n}", "x", 1, 1000) for n in range(1, 4)))
    con.execute("UPDATE register_lines SET igst = NULL WHERE invoice_no = 'A2'")
    con.execute(
        "UPDATE register_lines SET invoice_date = DATE '2024-07-01' WHERE invoice_no = 'A3'"
    )
    con.execute("UPDATE source_files SET period_end = DATE '2024-06-30' WHERE file_id = 3")
    reported(con, "Z9")

    assert credit(con) == [
        (3, D("3000"), 2, D("2000"), D("100"),
         "GST not known for 1 of them; 1 invoices of months with no GSTR-2B loaded not tested")
    ]  # fmt: skip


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

    con.execute("UPDATE stock_lines SET inward_quantity = NULL")
    assert con.execute(
        "SELECT DISTINCT quantity_from_before, value_from_before, note IS NULL FROM stock_age"
    ).fetchall() == [(None, None, False)]


def test_stock_with_no_ageing_is_blank_and_the_files_own_ageing_is_shown(con: Any) -> None:
    for row, aged, over_2, last in (
        (2, None, None, None),
        (3, 700, 300, date(2023, 3, 1)),
        (4, 5000, 0, date(2024, 6, 1)),
    ):
        insert(
            con, "stock_lines", file_id=4, sheet="S", row=row, item=f"I{row}", stock_group="g",
            unit_of_measure="NOS", closing_quantity=10, closing_value=1000, run_id="r0",
            aged_over_1_year=aged, aged_over_2_years=over_2, last_issue=last,
        )  # fmt: skip

    assert con.execute(
        "SELECT value_from_before, aged_over_1_year, aged_over_2_years, nothing_issued, "
        "left(note, 13) FROM stock_age ORDER BY item"
    ).fetchall() == [
        (None, None, None, None, "age not known"),
        (None, D("700"), D("300"), True, "aged as the c"),
        (None, D("5000"), D("0"), False, "the ageing co"),
    ]


def test_an_age_is_blank_when_the_file_lacks_a_band_of_it() -> None:
    profile = load_profile("stock_summary")
    bands = {"aged_1_to_2_years": 400, "aged_over_2_years": None}

    assert _age(bands, profile, "f")[:2] == [D("400"), None]
    assert _age({"aged_over_2_years": 300}, profile, "f")[:2] == [None, D("300")]
    assert _age({"aged_over_3_years": 300}, profile, "f")[:2] == [None, None]


def test_an_age_with_a_band_fin_cannot_read_is_not_known() -> None:
    with collecting():
        bands = {"aged_1_to_2_years": 400, "aged_over_2_years": "see note"}
        assert _age(bands, load_profile("stock_summary"), "f")[:2] == [None, None]


def test_filed_ageing_is_shown_with_no_closing_quantity(con: Any) -> None:
    insert(
        con, "stock_lines", file_id=4, sheet="S", row=2, item="I2", stock_group="g",
        unit_of_measure="NOS", closing_value=1000, inward_quantity=5, run_id="r0",
        aged_over_1_year=700,
    )  # fmt: skip

    assert con.execute(
        "SELECT quantity_from_before, value_from_before, aged_over_1_year FROM stock_age"
    ).fetchall() == [(None, None, D("700"))]


def test_supplier_totals_are_set_against_what_is_booked(con: Any) -> None:
    purchases(con, ("VEND-0001", "A1", "x", 1, 1000), ("VEND-0002", "B1", "x", 1, 3000))
    insert(
        con, "gstr2b_lines", file_id=3, sheet="S", row=7, period="FY25", vendor="VEND-0001",
        invoice_no="supplier total", document_type="supplier total",
        invoice_date=date(2025, 3, 31), taxable_value=600, igst=60, cgst=0, sgst=0, cess=0,
        run_id="r0",
    )  # fmt: skip

    assert con.execute(
        "SELECT vendor, invoices_not_in_2b, value_not_in_2b, gst_not_in_2b "
        "FROM gst_credit_by_supplier ORDER BY vendor"
    ).fetchall() == [
        ("VEND-0001", None, D("400"), D("40")),
        ("VEND-0002", 1, D("3000"), D("300")),
    ]

    con.execute("UPDATE gstr2b_lines SET cess = NULL")
    assert con.execute(
        "SELECT gst_not_in_2b FROM gst_credit_by_supplier WHERE vendor = 'VEND-0001'"
    ).fetchall() == [(D("40"),)]


def test_with_no_2b_the_credit_is_not_known(con: Any) -> None:
    purchases(con, ("VEND-0001", "A1", "x", 1, 1000))

    assert con.execute(
        "SELECT vendor, booked_value, gst_not_in_2b, left(note, 9) FROM gst_credit_by_supplier"
    ).fetchall() == [(None, D("1000"), None, "not known")]


def test_both_views_give_a_vendor_one_premium(con: Any) -> None:
    purchases(con, ("VEND-0001", "A1", "x", 300, 1000), ("VEND-0002", "B1", "x", 700, 2000))
    con.execute("CREATE OR REPLACE VIEW related_party_matches AS SELECT 1 AS engagement_id, "
                "'P' AS party, 'vendor' AS link_kind, 'VEND-0001' AS target")  # fmt: skip

    assert con.execute(
        "SELECT r.difference, v.difference FROM related_party_pricing r JOIN vendor_prices v "
        "ON v.vendor = 'VEND-0001'"
    ).fetchall() == [(D("142.86"), D("142.86"))]

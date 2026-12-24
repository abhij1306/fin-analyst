"""The cut-off tests on dispatch, booking and receipt dates, across the files of two years, and what
can explain a register above the reported figure (`fin.reconcile.causes`)."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb
import pytest

from fin.reconcile import causes, cutoff, sales_purchases
from fin.reconcile.base import count_text, needs_query

D = Decimal
ENGAGEMENT = {"engagement_id": 1, "periods": "FY25"}
YEAR = ("FY25", date(2024, 4, 1), date(2025, 3, 31))


@pytest.fixture
def con(company: duckdb.DuckDBPyConnection) -> Iterator[duckdb.DuckDBPyConnection]:
    company.execute(
        "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
        "VALUES ('FY25', 'open', 'r', now())"
    )
    for file_id, name in ((1, "fy25.xlsx"), (2, "fy26.xlsx")):
        company.execute(
            "INSERT INTO source_files VALUES (?, 1, 'registers', ?, 'x', 'a', 'FY25', "
            "'2024-04-01', '2025-03-31', 'audited', 'p', 'loaded', NULL, 'r', now(), NULL, NULL)",
            [file_id, name],
        )
    yield company


ROW = iter(range(2, 10_000))


def add(con: duckdb.DuckDBPyConnection, kind: str, number: str, day: str, **given: Any) -> None:
    line = {
        "file_id": 1, "sheet": "S", "row": next(ROW), "kind": kind, "invoice_no": number,
        "invoice_date": day, "product": "P", "amount_inr": 100, "period": "FY25", "run_id": "r",
        "segment": "core", "currency": "INR", "amount": 100,
        ("customer" if kind == "sales" else "vendor"): "X-1",
    } | given  # fmt: skip
    have = {
        c for (c,) in con.execute("SELECT column_name FROM (DESCRIBE register_lines)").fetchall()
    }
    line = {k: v for k, v in line.items() if k in have}
    names = ", ".join(f'"{k}"' for k in line)
    marks = ", ".join("?" for _ in line)
    con.execute(f"INSERT INTO register_lines ({names}) VALUES ({marks})", list(line.values()))


def test_goods_dispatched_after_the_year_end_are_a_sales_cutoff_line(con: Any) -> None:
    add(con, "sales", "S-1", "2025-03-28", dispatched_on="2025-04-07")
    add(con, "sales", "S-2", "2025-03-29", dispatched_on="2025-03-30")
    add(con, "sales", "S-3", "2025-04-02", dispatched_on="2025-03-31")
    add(con, "sales", "S-4", "2025-03-30")
    add(con, "sales", "S-5", "2025-08-30", dispatched_on="2025-03-20", file_id=2)

    lines = cutoff.sales_cutoff(con, "acme", ENGAGEMENT, "FY25").lines

    assert [x["key"] for x in lines if x["level"] == "invoice"] == ["S-1", "S-3", "S-5"]
    assert [x["key"] for x in lines if x["level"] == "coverage"] == ["no other date"]
    assert "dispatched 2025-04-07, after the year end" in lines[0]["note"]


def test_a_bill_of_the_year_booked_after_it_is_found_in_either_years_file(con: Any) -> None:
    add(con, "purchase", "P-1", "2025-01-10", booked_on="2025-04-06")
    add(con, "purchase", "P-2", "2025-03-20", booked_on="2025-04-12", file_id=2)
    add(con, "purchase", "P-3", "2025-04-03", received_on="2025-03-30", file_id=2)
    add(con, "purchase", "P-4", "2025-04-04", booked_on="2025-04-05", file_id=2)
    add(con, "purchase", "P-5", "2025-03-04", booked_on="2025-03-05")

    lines = cutoff.purchase_cutoff(con, "acme", ENGAGEMENT, "FY25").lines

    found = {x["key"]: x["left_source"] for x in lines if x["level"] == "invoice"}
    assert list(found) == ["P-1", "P-2", "P-3"]
    assert found["P-1"].startswith("fy25.xlsx")
    assert found["P-2"].startswith("fy26.xlsx")


def test_a_register_with_no_other_date_says_not_tested(con: Any) -> None:
    add(con, "sales", "S-1", "2025-03-28")
    add(con, "sales", "S-2", "2025-04-05")

    [line, *_] = cutoff.sales_cutoff(con, "acme", ENGAGEMENT, "FY25").lines

    assert (line["key"], line["kind"], line["left_amount"]) == ("not tested", "not_reconciled", 200)
    assert line["note"].startswith("not tested: no dispatch or service date on any of the 2")


def test_an_invoice_raised_twice_is_a_cause_only_when_it_fits_the_difference(con: Any) -> None:
    add(con, "sales", "S-1", "2024-06-03", quantity=2)
    add(con, "sales", "S-9", "2024-06-05", quantity=2)
    add(con, "sales", "S-10", "2024-06-06", quantity=3)
    add(con, "sales", "S-20", "2024-08-05", quantity=2)

    [line] = causes.lines(con, ENGAGEMENT, YEAR, "sales", D(100))

    assert (line["level"], line["key"], line["left_amount"]) == ("cause", "billed twice?", 100)
    assert line["note"].endswith("S-9 (as S-1)")
    assert needs_query(line, D(1)) is False
    assert causes.lines(con, ENGAGEMENT, YEAR, "sales", D(99)) == []
    assert causes.lines(con, ENGAGEMENT, YEAR, "sales", D(-100)) == []


def test_a_vendor_with_no_gst_and_a_late_booking_are_causes_of_purchases(con: Any) -> None:
    add(con, "purchase", "P-1", "2024-06-03", gst_total=18, booked_on="2024-06-04")
    add(con, "purchase", "P-2", "2025-03-20", gst_total=18, booked_on="2025-04-12")
    add(con, "purchase", "ALLOC-1", "2024-09-30", vendor="X-2", gst_total=0)

    found = causes.lines(con, ENGAGEMENT, YEAR, "purchase", D(200))

    assert [x["key"] for x in found] == ["booked after the year", "not a supplier? X-2"]
    assert "no GST on any line" in found[1]["note"]


def test_a_register_without_purchase_ids_calls_no_sale_unmatched(con: Any) -> None:
    add(con, "sales", "S-1", "2024-06-03")
    add(con, "purchase", "P-1", "2024-06-03", purchase_id="A")

    [line] = sales_purchases.compute(con, "acme", ENGAGEMENT, "FY25").lines

    assert (line["key"], line["note"]) == (
        "not tested",
        "not tested: no Purchase Id on the sales and no purchase names a sales invoice",
    )


def test_a_source_label_names_every_file() -> None:
    label = count_text({("a.xlsx", "S"): 715, ("b.xlsx", "S"): 17})
    assert "a.xlsx" in label and "b.xlsx" in label

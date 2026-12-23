"""The pure parts of fin.diligence: periods, amounts, query status changes, finding sources."""

from datetime import date
from decimal import Decimal

import pytest

from fin.diligence.engagement import parse_periods, parse_rupees, rupees, years_in
from fin.diligence.queries import allowed, finding_sources
from fin.periods import Calendar


def test_periods_are_years_of_the_calendar_each_once_and_in_its_order() -> None:
    cal = Calendar(
        4, [(date(2023, 4, 1), date(2024, 3, 31)), (date(2024, 4, 1), date(2024, 12, 31))]
    )
    periods = parse_periods(" FY26,fy24t , FY24")

    assert periods == ["FY26", "FY24T", "FY24"]
    assert years_in(periods, cal) == ["FY24", "FY24T", "FY26"]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("", "give at least one annual period, e.g. FY24,FY25,FY26"),
        ("FY25,FY25", "a period is given more than once: FY25,FY25"),
    ],
)
def test_bad_periods_are_refused(text: str, problem: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_periods(text)
    assert str(caught.value) == problem


@pytest.mark.parametrize("text", ["FY25,FY26-Q1", "FY25,FY24T"])
def test_a_period_that_is_no_year_of_the_calendar_is_refused(text: str) -> None:
    labels, cal = parse_periods(text), Calendar(4, [])

    with pytest.raises(ValueError) as caught:
        years_in(labels, cal)
    assert str(caught.value) == (
        f"not a year of the company's calendar: {text.split(',')[1]} (`fin period list`; e.g. "
        "FY24,FY25,FY26)"
    )


def test_amounts_are_exact_rupees() -> None:
    assert parse_rupees("-350000.5") == Decimal("-350000.50")
    assert parse_rupees("1e5") == Decimal("100000")


@pytest.mark.parametrize("text", ["1.005", "abc", "NaN", "Infinity"])
def test_amounts_that_would_be_rounded_or_are_not_numbers_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="is not an amount in rupees"):
        parse_rupees(text)


@pytest.mark.parametrize(
    "text", ["1e30", "123456789012345678901", "-1000000000000000000", "1e999999999999999999"]
)
def test_amounts_too_large_for_the_database_are_refused(text: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_rupees(text)
    assert str(caught.value) == f"{text!r} is too large for an amount in rupees (below 10^18)"


def test_the_largest_amount_is_accepted() -> None:
    assert parse_rupees("999999999999999999.99") == Decimal("999999999999999999.99")


def test_amounts_display_with_sign_before_the_rupee() -> None:
    assert rupees(Decimal("-35000000.00")) == "-₹35,000,000.00"
    assert rupees(Decimal("1250.5")) == "₹1,250.5"
    assert rupees(None) == "n/a"


def test_a_query_with_no_amount_lists_it_as_n_a_not_a_dash() -> None:
    from fin.diligence.queries import format_query

    row = {
        "query_id": 7, "status": "draft", "period": "FY25", "scope": "standalone",
        "amount": None, "origin": "manual", "finding_id": None, "question": "Why?",
        "sources": "tb.xlsx TB!A1", "answer": None, "answer_source": None, "note": None,
    }  # fmt: skip
    assert format_query(row).splitlines()[0] == "#7 draft FY25 standalone n/a (manual): Why?"


@pytest.mark.parametrize(
    ("current", "target", "expected"),
    [
        ("draft", "approved", True),
        ("approved", "sent", True),
        ("sent", "answered", True),
        ("answered", "closed", True),
        ("answered", "withdrawn", True),
        ("draft", "sent", False),
        ("approved", "approved", False),
        ("sent", "closed", False),
        ("closed", "withdrawn", False),
        ("withdrawn", "withdrawn", False),
        ("draft", "draft", False),
    ],
)
def test_query_status_changes(current: str, target: str, expected: bool) -> None:
    assert allowed(current, target) is expected


def test_finding_sources_name_both_files_and_cells() -> None:
    finding = {
        "finding_id": 3,
        "file_name": "b.xlsx",
        "fin_source": "P&L!C7",
        "other_file": "a.xlsx",
        "other_source": "P&L!B7",
    }
    assert finding_sources(finding) == "b.xlsx P&L!C7; a.xlsx P&L!B7"
    assert finding_sources(finding | {"other_file": None}) == "b.xlsx P&L!C7; b.xlsx P&L!B7"
    no_cells = finding | {"fin_source": None, "other_source": None}
    assert finding_sources(no_cells) == "b.xlsx; a.xlsx"
    assert finding_sources(no_cells | {"other_file": None}) == "b.xlsx"

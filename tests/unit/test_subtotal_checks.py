"""What the subtotal check (E402, `fin.validate.gates`) covers: the cash flow, statements rounded to
whole units, a management P&L's total expenditure, and memo lines that are no part of a subtotal."""

from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from tests.helpers import fin_output, rows_in


def load(path: Path, title: str, unit: str, lines: list[tuple[str, Any]]) -> str:
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = title
    sheet.append([unit])
    sheet.append(["Particulars", "Year ended 31.03.2025"])
    for line in lines:
        sheet.append(line)
    book.save(path / "t.xlsx")
    return fin_output("ingest", "acme", str(path / "t.xlsx"), code=0)


def findings(root: Path) -> list[tuple[Any, ...]]:
    return rows_in(root, "acme", "SELECT code, label, difference FROM findings ORDER BY finding_id")


CASH_FLOW = [
    ("Net cash from operating activities", 900.5),
    ("Purchase of property, plant and equipment", -300.0),
    ("Interest received", 20.0),
    ("Net cash used in investing activities", -280.0),
    ("Net cash used in financing activities", -400.0),
    ("Net increase in cash and cash equivalents", 220.5),
]


@pytest.mark.parametrize(
    ("line", "value", "expected"),
    [
        (0, 900.5, []),
        (0, 1400.5, [("E402", "net_change_cash", 50000000)]),
        (1, 300.0, [("E402", "cfi", 60000000)]),
    ],
)
def test_the_cash_flow_must_add_up_and_print_payments_as_negative(
    init_root: Path, tmp_path: Path, line: int, value: float, expected: list[tuple[Any, ...]]
) -> None:
    lines = list(CASH_FLOW)
    lines[line] = (lines[line][0], value)
    load(tmp_path, "Cash flow statement", "(₹ in Lakhs)", lines)
    assert findings(init_root) == expected


@pytest.mark.parametrize(
    ("total", "expected"), [(1001, []), (1003, [("E402", "total_income", -3000000)])]
)
def test_a_statement_in_whole_millions_may_be_off_by_half_a_million_a_line(
    init_root: Path, tmp_path: Path, total: int, expected: list[tuple[Any, ...]]
) -> None:
    lines = [("Revenue from operations", 900), ("Other income", 100), ("Total income", total)]
    load(tmp_path, "Profit and loss", "(₹ in millions)", [*lines, ("Basic EPS", 12.34)])
    assert findings(init_root) == expected


@pytest.mark.parametrize(
    ("total", "expected"),
    [(700, []), (750, [("E402", "profit_before_exceptional_items", 5000000),
                       ("E402", "total_expenses", 5000000)])],
)  # fmt: skip
def test_a_total_expenditure_above_interest_and_depreciation_ties_without_them(
    init_root: Path, tmp_path: Path, total: int, expected: list[tuple[Any, ...]]
) -> None:
    out = load(
        tmp_path,
        "Profit and loss",
        "(₹ in Lakhs)",
        [
            ("Sales", 1000.5),
            ("Expenditure", None),
            ("Salaries and wages", 300.25),
            ("Other expenses", 399.75),
            ("Total expenditure", total),
            ("EBITDA", 300.5),
            ("EBITDA margin %", 30.03),
            ("No. of employees", 240),
            ("Interest", 40),
            ("Depreciation", 60),
            ("Profit before exceptional items and tax", 200.5),
        ],
    )
    assert "3 unmapped labels" in out
    assert sorted(findings(init_root)) == expected
    [(message,)] = rows_in(
        init_root,
        "acme",
        "SELECT count(*) FROM checks_not_run WHERE check_name = 'subtotal'",
    )
    assert message == 0


@pytest.mark.parametrize(
    ("salaries", "other", "expected"),
    [(500, 50, []), (700, 50, [("E402", "total_expenses", 20000000)]), (700, -250, [])],
)
def test_mapped_costs_over_the_printed_total_are_a_finding_with_lines_unmapped(
    init_root: Path, tmp_path: Path, salaries: int, other: int, expected: list[tuple[Any, ...]]
) -> None:
    lines = [("Employee benefits expense", salaries), ("Sundry recoveries", other)]
    load(tmp_path, "Profit and loss", "(₹ in Lakhs)", [*lines, ("Total expenses", 500)])
    assert findings(init_root) == expected


def test_costs_printed_below_the_total_expenditure_do_not_exceed_it_with_lines_unmapped(
    init_root: Path, tmp_path: Path
) -> None:
    above = [("Employee benefits expense", 450), ("Sundry recoveries", 50)]
    below = [("Finance costs", 40), ("Depreciation and amortisation expense", 30)]
    load(tmp_path, "Profit and loss", "(₹ in Lakhs)", [*above, ("Total expenditure", 500), *below])
    assert findings(init_root) == []


def test_a_total_printed_twice_counts_once(init_root: Path, tmp_path: Path) -> None:
    lines = [("Total income", 500), ("Total expenses", 400), ("Profit before tax", 100)]
    again = ("Profit for the period (before tax)", 100)
    load(tmp_path, "Profit and loss", "(₹ in Lakhs)", [*lines, again])
    assert findings(init_root) == []
    assert rows_in(init_root, "acme", "SELECT value FROM current_facts WHERE account = 'pbt'") == [
        (10000000,)
    ]

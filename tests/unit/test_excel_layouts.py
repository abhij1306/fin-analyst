"""Ordinary Indian Excel layouts of the statements (`fin.extract.excel_headers`,
`fin.extract.excel`): headers, serial-number columns, unlabelled totals, signature blocks, several
statements on one sheet; and those fin must not read: two columns of one period, figures under no
header."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from fin.audit.errors import ActionInvalid, FinError
from fin.extract.excel import ExcelExtraction, extract_workbook
from fin.extract.excel_periods import parse_period
from fin.extract.units import unit_in
from fin.periods import Calendar

UNIT = ["(₹ in Lakhs)"]
FY25, FY24 = date(2025, 3, 31), date(2024, 3, 31)


def book(path: Path, sheets: dict[str, list[list[Any]]], merges: tuple[str, ...] = ()) -> Path:
    made = Workbook()
    made.remove(made.worksheets[0])
    for title, rows in sheets.items():
        sheet = made.create_sheet(title)
        for row in rows:
            sheet.append(row)
        for span in merges:
            sheet.merge_cells(span)
    made.save(path)
    return path


def read(path: Path, made: dict[str, list[list[Any]]], **options: Any) -> ExcelExtraction:
    return extract_workbook(book(path / "t.xlsx", made), Calendar(4, []), **options)


def cells(found: ExcelExtraction) -> list[tuple[str, str]]:
    return [(v.cell, v.label) for v in found.values]


def reasons(found: ExcelExtraction) -> list[str]:
    return [str(h.as_dict()["reason"]).split(": ", 1)[1] for h in found.held]


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("FY25", FY25),
        ("FY 2024-25", FY25),
        ("F.Y. 2024-25", FY25),
        ("2024-25", FY25),
        ("2023-2024", FY24),
        ("31.03.25", FY25),
        ("31-Mar-25", FY25),
        ("Mar-25", FY25),
        ("As at March 2025", FY25),
        ("As at 31st March, 2025 (Rs. in Lakhs)", FY25),
        ("As at 31.03.2025\nAmount (₹)", FY25),
        ("As at 31 March 2024 (Restated)", FY24),
        ("As at 31 March 2024\n(Restated)", FY24),
        ("Restated 31 March 2024", FY24),
        ("March 31, 2024*", FY24),
        ("As at 31 March 2025 (Provisional)", FY25),
        ("FY 26E", None),
        ("2024-26", None),
        ("31.03.2026 (Projected)", None),
        ("31.03.2026 (Rs. in Lakhs) Budget", None),
        ("Q1 FY25", date(2024, 6, 30)),
        ("H1 FY 2025-26", date(2025, 9, 30)),
        ("FY26-9M", date(2025, 12, 31)),
        ("Apr-Sep 2025", date(2025, 9, 30)),
        ("April to September FY26", date(2025, 9, 30)),
        ("Oct-Mar FY25", FY25),
        ("Apr'24 - Mar'25", FY25),
        ("01-Apr-2025 to 30-Sep-2025 (Unaudited)", date(2025, 9, 30)),
        ("For the period 1 April 2025 to 30 September 2025", date(2025, 9, 30)),
        ("H3 FY26", None),
        ("Apr-Sales 2025", None),
        ("Note 25", None),
        ("1 April 2023 (Restated)", None),
    ],
)
def test_a_period_header_as_companies_type_it(cell: str, expected: date | None) -> None:
    assert parse_period(cell) == expected


def test_a_financial_year_ends_where_the_companys_calendar_says() -> None:
    fifteen_months = Calendar(4, [(date(2023, 4, 1), date(2024, 6, 30))])
    assert parse_period("FY24", fifteen_months) == date(2024, 6, 30)
    assert parse_period("FY25", Calendar(1, [])) == date(2025, 12, 31)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(₹ in '000)", "thousand"),
        ("(Amount in Rs. '000)", "thousand"),
        ("(Rs. in Cr.)", "crore"),
        ("(Rs. in Crs)", "crore"),
        ("₹ in Mn", "million"),
        ("INR Mn", "million"),
        ("Indian Rupees Lakhs", "lakh"),
        ("(₹ in hundreds)", "hundred"),
        ("(Amount in Rs.)", "rupees"),
        ("(Amount in ₹)", "rupees"),
        ("(in Rs.)", "rupees"),
        ("Earnings per share (in Rs.)", None),
        ("Face value in Rs. 10 each", None),
    ],
)
def test_a_unit_line_as_companies_type_it(text: str, expected: str | None) -> None:
    assert unit_in(text) == expected


def test_a_title_row_with_the_date_is_not_the_header(tmp_path: Path) -> None:
    rows = [["Balance Sheet"], ["As at 31 March 2025"], UNIT, ["Particulars", "FY25"], ["Cash", 5]]
    found = read(tmp_path, {"BS": rows})
    assert cells(found) == [("B5", "Cash")]
    assert found.held == []


def test_a_month_shown_for_the_first_of_the_month_is_that_months_end(tmp_path: Path) -> None:
    path = tmp_path / "t.xlsx"
    made = Workbook()
    sheet = made.worksheets[0]
    sheet.title = "Balance Sheet"
    for row in (UNIT, ["Particulars", datetime(2025, 3, 1)], ["Cash", 5]):
        sheet.append(row)
    sheet["B2"].number_format = "mmm-yy"
    made.save(path)
    assert [v.period_end for v in extract_workbook(path, Calendar(4, [])).values] == [FY25]


@pytest.mark.parametrize(
    "header",
    [
        ["Particulars", "31.03.2025", "31.03.2025", "31.03.2025"],
        ["Particulars", "31.03.2025", "Year ended 31.03.2025", "FY25"],
    ],
)
def test_two_columns_of_one_period_leave_the_sheet_unread_and_the_others_load(
    tmp_path: Path, header: list[Any]
) -> None:
    profit = [["Statement of Profit and Loss"], UNIT, header, ["Revenue", 10, 5, 15]]
    balance = [UNIT, ["Particulars", "31.03.2025"], ["Cash", 5]]
    found = read(tmp_path, {"PL": profit, "Balance Sheet": balance})
    assert cells(found) == [("B3", "Cash")]
    [held] = [h.as_dict() for h in found.held]
    assert (held["sheet"], held["statement"], held["code"]) == ("PL", "profit_and_loss", "E202")
    assert "columns B, C, D all give FY25 standalone" in str(held["reason"])


def test_two_sheets_of_one_period_are_not_added_however_they_name_it(tmp_path: Path) -> None:
    def sheet(title: str, header: str, figure: int) -> list[list[Any]]:
        return [[title], UNIT, ["Particulars", header], ["Revenue", figure]]

    found = read(
        tmp_path,
        {
            "One": sheet("Standalone Statement of Profit and Loss", "31.03.2025", 10),
            "Two": sheet("Statement of Profit and Loss", "Year ended 31.03.2025", 11),
        },
    )
    assert [v.sheet for v in found.values] == ["One"]
    assert "its profit_and_loss for FY25 repeats sheet 'One'" in reasons(found)[0]


def test_last_years_column_printed_again_on_its_own_sheet_is_not_a_finding(tmp_path: Path) -> None:
    def sheet(*header: str) -> list[list[Any]]:
        return [["Balance Sheet"], UNIT, ["Particulars", *header], ["Cash", 5, 5]]

    found = read(
        tmp_path,
        {"BS 25": sheet("31.03.2025", "31.03.2024"), "BS 24": sheet("31.03.2024", "31.03.2023")},
    )
    assert [(v.sheet, v.period) for v in found.values] == [
        ("BS 25", "FY25"),
        ("BS 25", "FY24"),
        ("BS 24", "FY23"),
    ]
    assert found.held == []


def test_columns_right_of_the_period_with_no_header_are_named(tmp_path: Path) -> None:
    rows = [
        ["Profit and Loss"],
        UNIT,
        ["Particulars", "31.03.2025", None, "31.03.2024", None, "% change"],
        ["Revenue", None, 500, None, 400, 25],
        ["Wages", 30, None, 20, None, 50],
    ]
    path = book(tmp_path / "t.xlsx", {"P&L": rows}, ("B3:C3", "D3:E3"))
    found = extract_workbook(path, Calendar(4, []))
    assert cells(found) == [("B5", "Wages"), ("D5", "Wages")]
    assert reasons(found) == [
        "columns with no period header of their own (blank, or merged with the column left of "
        "them) were not read: C (1 figures), E (1 figures)"
    ]


def test_a_serial_number_column_is_not_the_label(tmp_path: Path) -> None:
    rows = [
        UNIT,
        ["Sr. No.", "Particulars", "Note", "31.03.2025"],
        ["I.", "Assets", None, None],
        ["(a)", "Inventories", 3, 10],
        ["1.1", "Cash", 4, 5],
    ]
    found = read(tmp_path, {"Balance Sheet": rows})
    assert [(v.section, v.label) for v in found.values] == [
        ("Assets", "Inventories"),
        ("Assets", "Cash"),
    ]


def test_a_sheet_fin_cannot_read_does_not_stop_the_others(tmp_path: Path) -> None:
    balance = [UNIT, ["Particulars", "31.03.2025"], ["Cash", 5]]
    projected = [["Projected Profit & Loss"], UNIT, ["Particulars", "FY 26E"], ["Revenue", 90]]
    index = [["Index"], ["Balance Sheet", 1], ["Profit and Loss", 2]]
    found = read(tmp_path, {"Index": index, "Balance Sheet": balance, "Budget": projected})
    assert cells(found) == [("B3", "Cash")]
    assert found.skipped_sheets == ["Index"]
    assert reasons(found) == ["no header row with periods such as 31.03.2025 or FY25"]


def test_a_unit_row_under_the_dates_is_the_unit_line(tmp_path: Path) -> None:
    rows = [["Particulars", "31.03.2025"], [None, "Rs. in Lakhs"], ["Cash", 5]]
    found = read(tmp_path, {"Balance Sheet": rows})
    assert [(v.unit, v.rupees) for v in found.values] == [("lakh", Decimal(500000))]
    assert found.held == []


def test_a_unit_word_wins_over_plain_rupees(tmp_path: Path) -> None:
    rows = [["All amounts in INR"], UNIT, ["Particulars", "31.03.2025"], ["Cash", 5]]
    assert [v.unit for v in read(tmp_path, {"Balance Sheet": rows}).values] == ["lakh"]


def test_notes_are_not_a_statement_wherever_they_stand(tmp_path: Path) -> None:
    def sheet(title: str, figure: int) -> list[list[Any]]:
        return [["Acme Limited"], [title], UNIT, ["Particulars", "31.03.2025"], ["Cash", figure]]

    found = read(
        tmp_path,
        {
            "Sheet1": sheet("Notes forming part of the Balance Sheet", 1),
            "Notes to PL": sheet("Statement of Profit and Loss", 2),
            "BS": sheet("Balance Sheet", 3),
        },
    )
    assert [(v.sheet, v.raw) for v in found.values] == [("BS", "3")]
    assert found.skipped_sheets == ["Sheet1", "Notes to PL"]
    assert found.held == []


def test_a_signature_block_is_not_read(tmp_path: Path) -> None:
    rows = [
        UNIT,
        ["Particulars", "31.03.2025", "31.03.2024"],
        ["Cash", 5, 4],
        ["As per our report of even date", "For and on behalf of the Board"],
        ["Partner", "Director", "Director"],
        ["Membership No. 512345", "DIN: 01234567", 7654321],
        ["Date: 12-09-2025", datetime(2025, 9, 30)],
    ]
    found = read(tmp_path, {"Balance Sheet": rows})
    assert cells(found) == [("B3", "Cash"), ("C3", "Cash")]
    assert found.held == []


def test_every_line_of_the_sign_off_is_kept_for_the_basis(tmp_path: Path) -> None:
    rows = [
        UNIT, ["Particulars", "31.03.2025"], ["Cash", 5], ["For and on behalf of the Board"],
        ["Partner"], ["UDIN: 25000000FICTION001"],
    ]  # fmt: skip
    found = read(tmp_path, {"Balance Sheet": rows})
    assert found.titles[-1] == ("Balance Sheet", "udin: 25000000fiction001")


def test_a_half_year_heading_with_its_unit_is_a_half_year(tmp_path: Path) -> None:
    rows = [["Statement of Profit and Loss"], ["Particulars", "H2 FY26 (Rs in Lakhs)"]]
    found = read(tmp_path, {"PL": [*rows, *(r[:2] for r in PNL)]})
    assert {v.period for v in found.values} == {"FY26-H2"}


def test_an_unlabelled_total_is_left_out_and_any_other_unlabelled_row_is_named(
    tmp_path: Path,
) -> None:
    rows = [
        UNIT,
        ["Particulars", "31.03.2025", "31.03.2024"],
        ["Goodwill", 7, 7],
        ["Share capital", 10, 10],
        ["Reserves and surplus", 20.5, 15],
        [None, 30.5, 25],
        ["Borrowings", 4, 3],
        [None, 99, 98],
    ]
    found = read(tmp_path, {"Balance Sheet": rows})
    assert sorted({v.label for v in found.values}) == [
        "Borrowings",
        "Goodwill",
        "Reserves and surplus",
        "Share capital",
    ]
    assert reasons(found) == ["a row of figures with no label (B8, C8) was not read"]


def test_statements_under_their_own_titles_on_one_sheet_are_each_read(tmp_path: Path) -> None:
    rows = [
        ["Balance Sheet"],
        UNIT,
        ["Particulars", "31.03.2025", "31.03.2024"],
        ["Cash", 5, 4],
        ["This is the Balance Sheet referred to in our report of even date"],
        ["Statement of Profit and Loss"],
        ["Particulars", "31.03.2025", "31.03.2024"],
        ["Revenue", 50, 40],
        ["Note 3: Share capital"],
        ["Particulars", "31.03.2025", "31.03.2024"],
        ["Issued", 1, 1],
    ]
    found = read(tmp_path, {"Financials": rows})
    assert [(v.statement, v.cell, v.unit) for v in found.values] == [
        ("balance_sheet", "B4", "lakh"),
        ("balance_sheet", "C4", "lakh"),
        ("profit_and_loss", "B8", "lakh"),
        ("profit_and_loss", "C8", "lakh"),
    ]
    assert found.skipped_sheets == ["Financials from row 9"]
    assert found.held == []


def test_a_second_company_under_the_first_is_not_added_and_a_repeated_header_goes_on(
    tmp_path: Path,
) -> None:
    header = ["Particulars", "31.03.2025", "31.03.2024"]
    rows = [
        ["Balance Sheet"], UNIT, header, ["Share capital", 5, 4],
        ["ASSETS"], header, ["Cash", 5, 4],
        ["Acme Tools: Balance Sheet"], header, ["Cash", 70, 60],
        ["Other"], ["Particulars", "31.03.2023", "31.03.2022"], ["Cash", 3, 2],
    ]  # fmt: skip
    found = read(tmp_path, {"Group": rows})
    assert cells(found) == [
        ("B4", "Share capital"),
        ("C4", "Share capital"),
        ("B7", "Cash"),
        ("C7", "Cash"),
    ]
    second, first = (str(h.as_dict()["reason"]) for h in found.held)
    assert "repeats sheet 'Group'" in first
    assert "row 12: a second header with other periods" in second


def test_an_abbreviated_consolidated_sheet_is_consolidated(tmp_path: Path) -> None:
    rows = [["Balance Sheet"], UNIT, ["Particulars", "31.03.2025"], ["Cash", 5]]
    found = read(tmp_path, {"BS-SA": rows, "BS-Conso": rows})
    assert [(v.sheet, v.scope) for v in found.values] == [
        ("BS-SA", None),
        ("BS-Conso", "consolidated"),
    ]
    assert found.held == []


def test_only_the_sheets_named_are_read(tmp_path: Path) -> None:
    rows = [["Balance Sheet"], UNIT, ["Particulars", "31.03.2025"], ["Cash", 5]]
    found = read(tmp_path, {"BS-A": rows, "BS-B": rows}, sheets=("BS-B",))
    assert [v.sheet for v in found.values] == ["BS-B"]
    assert found.held == []
    with pytest.raises(ActionInvalid, match="no sheet 'BS-C'; its sheets are 'BS-A', 'BS-B'"):
        extract_workbook(tmp_path / "t.xlsx", Calendar(4, []), sheets=("BS-C",))


def test_a_sheet_of_months_is_not_read_as_a_year(tmp_path: Path) -> None:
    rows = [
        ["Monthly Profit and Loss"],
        UNIT,
        ["Particulars", "Feb-25", "Mar-25"],
        ["Revenue", 1, 2],
    ]
    path = book(tmp_path / "t.xlsx", {"MIS": rows})
    with pytest.raises(FinError) as caught:
        extract_workbook(path, Calendar(4, []))
    assert caught.value.code == "E202"
    step = caught.value.what_to_do(company="acme", file="mis.xlsx") or ""
    assert "--kind table" in step


PNL = [
    ["Revenue from operations", 1000.0, 900.0],
    ["Other income", 10.0, 9.0],
    ["Total income", 1010.0, 909.0],
    ["Employee benefits expense", 600.0, 500.0],
    ["Total expenses", 600.0, 500.0],
    ["Profit before tax", 410.0, 409.0],
    ["Profit for the year", 410.0, 409.0],
]
SHEET_HALVES = [
    ["EQUITY AND LIABILITIES"],
    ["Share capital", 100.0],
    ["TOTAL", 100.0],
    ["ASSETS"],
    ["Inventories", 100.0],
    ["TOTAL", 100.0],
]


@pytest.mark.parametrize(
    "heading",
    [
        "2. Significant accounting policies",
        "21. Employee benefits expense",
        "Employee benefits expense",
        "Notes forming part of the financial statements",
    ],
)
def test_the_notes_under_a_statement_on_its_sheet_are_not_lines_of_it(
    tmp_path: Path, heading: str
) -> None:
    head = [["Statement of Profit and Loss"], UNIT, ["Particulars", "2024-25", "2023-24"]]
    eps = [["16. Earnings per share"], ["Basic", 4.1, 4.0]]
    notes = [[heading], ["Salaries & Wages", 550.0, 450.0], ["Particulars", "2024-25", "2023-24"]]
    found = read(tmp_path, {"FS": [*head, *PNL, *eps, *notes, ["Total", 600.0, 500.0]]})
    assert [label for _, label in cells(found)][-2:] == ["Basic", "Basic"]
    assert found.skipped_sheets == ["FS from row 13"]
    assert found.held == []


def test_notes_under_a_statement_with_a_serial_number_column_are_not_lines_of_it(
    tmp_path: Path,
) -> None:
    head = [["Statement of Profit and Loss"], UNIT, ["S.No.", "Particulars", "2024-25"]]
    lines = [[f"{n}.", *row[:2]] for n, row in enumerate(PNL, start=1)]
    notes = [["21.", "Employee benefits expense"], ["", "Salaries & Wages", 550.0]]
    found = read(tmp_path, {"FS": [*head, *lines, *notes]})
    assert cells(found)[-1][1] == "Profit for the year"
    assert found.skipped_sheets == ["FS from row 11"]


def test_equal_asset_subtotals_do_not_end_a_balance_sheet(tmp_path: Path) -> None:
    assets = [
        ["1. Non-current assets"], ["Property, plant and equipment", 50.0],
        ["Total non-current assets", 50.0], ["2. Current assets"], ["Inventories", 50.0],
        ["Total current assets", 50.0], ["Total assets", 100.0],
    ]  # fmt: skip
    sources = [
        ["3. Equity and liabilities"], ["Share capital", 100.0],
        ["Total equity and liabilities", 100.0],
    ]  # fmt: skip
    head = [["Balance Sheet"], UNIT, ["Particulars", "31-Mar-2025"]]
    found = read(tmp_path, {"BS": [*head, *assets, *sources]})
    assert [label for _, label in cells(found)][-2:] == [
        "Share capital",
        "Total equity and liabilities",
    ]
    assert found.skipped_sheets == []


def test_a_half_year_profit_and_loss_above_the_balance_sheet_is_read(tmp_path: Path) -> None:
    title = ["Balance Sheet and P&L for the half year ended 30-Sep-2025"]
    pnl = [row[:2] for row in PNL]
    note = ["Notes: 1. Income tax will be provided at year end."]
    found = read(
        tmp_path,
        {"Prov": [title, UNIT, ["Particulars", "Apr-Sep 2025"], *pnl, note,
                  ["Particulars", "30-Sep-2025"], *SHEET_HALVES]},
    )  # fmt: skip
    assert [(v.statement, v.period, v.cell) for v in found.values] == [
        *(("profit_and_loss", "FY26-H1", f"B{n}") for n in range(4, 11)),
        *(("balance_sheet", "FY26-H1", f"B{n}") for n in (14, 15, 17, 18)),
    ]
    assert (found.held, found.skipped_sheets) == ([], [])


@pytest.mark.parametrize("pnl_first", [True, False])
def test_a_statement_whose_header_names_no_period_is_held(tmp_path: Path, pnl_first: bool) -> None:
    pnl = [["Statement of Profit and Loss"], ["Particulars", "Current half"], *(r[:2] for r in PNL)]
    sheet = [["Balance Sheet"], UNIT, ["Particulars", "30-Sep-2025"], *SHEET_HALVES]
    found = read(tmp_path, {"FS": [*pnl, *sheet] if pnl_first else [*sheet, *pnl]})
    assert {v.statement for v in found.values} == {"balance_sheet"}
    assert len(found.values) == 4
    [reason] = reasons(found)
    assert ("7 rows of figures above" if pnl_first else "names no period") in reason

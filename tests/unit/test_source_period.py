"""The period a source export's header lines give (`fin.extract.source_period`), and `--as-on`."""

from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from fin.diligence import vouchers
from fin.extract.ledger import Given, read_table
from fin.extract.profiles import parse_profile
from fin.extract.source_period import period_in
from fin.unread import collecting

STOCK = """
kind = "stock"
[columns]
"Particulars" = "item"
"Closing Value" = "closing_value"
"""
DAY_BOOK = """
kind = "ledger_vouchers"
[columns]
"Date" = "date"
"Particulars" = "particulars"
"Vch Type" = "voucher_type"
"Vch No." = "voucher_no"
"Debit" = "debit"
"Credit" = "credit"
[rows]
block = "particulars"
"""
BANK = """
kind = "bank"
[columns]
"Date" = "date"
"Remarks" = "remarks"
"Debit" = "debit"
"Credit" = "credit"
"Balance" = "balance"
"""
YEAR = (date(2024, 4, 1), date(2025, 3, 31))
HALF_END = (date(2024, 9, 30), date(2024, 9, 30))


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (["Stock Summary FY 2024-25"], YEAR),
        (["H1 FY 2024-25"], (date(2024, 4, 1), date(2024, 9, 30))),
        (["Q1 FY 2024-25"], None),
        (["9M FY 2024-25"], None),
        (["FY 2024-25 (Q3)"], None),
        (["For the quarter ended 31-Mar-2025"], None),
        (["For the year ended 31-Mar-2025"], (date(2025, 3, 31), date(2025, 3, 31))),
        (["FY 2024-25", "As on 30-Sep-2024"], HALF_END),
        (["FY 2024-25", "Printed as on 05-Jun-2025"], YEAR),
        (["1-Apr-2024 to 31-Mar-2025", "As on 30-Sep-2024"], YEAR),
    ],
)
def test_a_header_line_gives_the_period_it_names_and_no_longer_one(
    lines: list[str], expected: tuple[date, date] | None
) -> None:
    assert period_in(lines, parse_profile("stock_plain", STOCK)) == expected


def test_a_month_only_date_is_its_months_end_beside_formats_with_a_day() -> None:
    top = 'date_format = ["%d-%b-%Y", "%b-%Y"]\nperiod = "as on (?P<date>.+)"\n'
    profile = parse_profile("stock_plain", top + STOCK)
    assert period_in(["As on Mar-2025"], profile) == (date(2025, 3, 31), date(2025, 3, 31))


def write(path: Path, lines: list[list[object]]) -> Path:
    book = Workbook()
    assert book.active is not None
    for line in lines:
        book.active.append(line)
    book.save(path)
    return path


def test_as_on_is_said_to_be_unused_when_the_file_gives_its_period(tmp_path: Path) -> None:
    rows = [["1-Apr-2024 to 31-Mar-2025"], ["Particulars", "Closing Value"], ["Bolts", 100]]
    path = write(tmp_path / "stock.xlsx", rows)
    draft = parse_profile("stock_plain", STOCK)

    table = read_table(path, "stock", draft, given=Given(as_on=date(2024, 9, 30)))
    same = read_table(path, "stock", draft, given=Given(as_on=date(2025, 3, 31)))

    said = "--as-on 2024-09-30 is not used: the file gives its own period"
    assert (table.start, table.end) == YEAR
    assert said in table.said
    assert not any("--as-on" in line for line in same.said)


@pytest.mark.parametrize(
    "first",
    [
        ["02-Apr-2024", None, "Receipt", "2", 50, None],
        ["2nd of April", "Cash", "Receipt", "2", 50, None],
    ],
)
def test_a_day_book_voucher_whose_first_line_is_left_out_does_not_join_the_one_before(
    tmp_path: Path, first: list[object]
) -> None:
    rows = [
        ["Day Book"],
        ["1-Apr-2024 to 31-Mar-2025"],
        ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"],
        ["01-Apr-2024", "Cash", "Receipt", "1", 100, None],
        [None, "Sales", None, None, None, 100],
        first,
        [None, "Sales", None, None, None, 50],
    ]
    path = write(tmp_path / "daybook.xlsx", rows)
    draft = parse_profile("day_book_plain", DAY_BOOK)
    with collecting(keep_cells=True) as notes:
        entries, _ = vouchers.read_lines(read_table(path, "ledger_vouchers", draft), path.name)
    assert [e.row for e in entries] == [4, 5]
    left = [n["label"] for n in notes if n["finding"] == "row_left_out"]
    assert left == ["Sheet!6", "Sheet!7"]


def test_a_day_book_line_with_no_ledger_is_left_out_with_a_finding(tmp_path: Path) -> None:
    rows = [
        ["Day Book"],
        ["1-Apr-2024 to 31-Mar-2025"],
        ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"],
        ["01-Apr-2024", "Cash", "Receipt", "1", 100, None],
        [None, "Sales", None, None, None, 100],
        ["02-Apr-2024", "Cash", "Receipt", "2", 50, None],
        [None, None, None, None, None, 50],
        ["03-Apr-2024", "Cash", "Receipt", "3", 70, None],
        [None, "Sales", None, None, None, 70],
    ]
    path = write(tmp_path / "daybook.xlsx", rows)
    draft = parse_profile("day_book_plain", DAY_BOOK)
    with collecting(keep_cells=True) as notes:
        entries, _ = vouchers.read_lines(read_table(path, "ledger_vouchers", draft), path.name)

    assert [(e.row, e.ledger) for e in entries] == [
        (4, "Cash"), (5, "Sales"), (6, "Cash"), (8, "Cash"), (9, "Sales"),
    ]  # fmt: skip
    assert [n["label"] for n in notes if n["finding"] == "row_left_out"] == ["Sheet!7"]


def test_a_bank_sheet_that_states_no_period_is_of_the_one_the_others_state(tmp_path: Path) -> None:
    book = Workbook()
    book.remove(book.worksheets[0])
    top = [["1-Apr-2024 to 31-Mar-2025"], ["Date", "Remarks", "Debit", "Credit", "Balance"]]
    for title, lines in (("Page 1", top), ("Page 2", top[1:])):
        sheet = book.create_sheet(title)
        for line in (*lines, ["01-Apr-2024", title, None, 100, 100]):
            sheet.append(line)
    path = tmp_path / "bank.xlsx"
    book.save(path)

    table = read_table(path, "bank", parse_profile("bank_plain", BANK))

    assert (table.start, table.end) == YEAR
    assert [r.sheet for r in table.rows] == ["Page 1", "Page 2"]

"""Exports as Tally, the banks and billing systems print them, which a diligence source file's
loader reads as filed: sides on the figures, dates and headers in their usual forms, sheets per
year, text files, and what it says about the columns it leaves out."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from fin.audit.errors import FileUnreadable, LayoutUnknown
from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.profiles import DATA_FOLDER, Profile, parse_profile
from fin.ingest_read import is_document
from fin.plain.read import read_tables
from tests.engagement_root import engagement_folder
from tests.helpers import fin, plain, rows

XLS = Path(__file__).parents[1] / "fixtures" / "xls" / "trial_balance.xls"
FIGURES = (
    "SELECT ledger, closing_debit, closing_credit FROM trial_balance WHERE row_type = 'ledger'"
)
FINDINGS = "SELECT finding FROM findings WHERE status = 'open' ORDER BY finding_id"
SALES = """
kind = "registers"
date_format = "%d/%m/%Y"
unit = 1
[sales.columns]
"Inv No" = "invoice_no"
"Date" = "invoice_date"
"Client" = "customer"
"Brand" = "product_line"
"Ccy Amt" = "amount"
"Fx" = "currency_rate"
"Value" = "amount_inr"
[rows]
skip = ["Total"]
"""
GSTR2B = """
kind = "gst"
gst_return = "gstr2b"
[columns]
"Trade/Legal name" = "vendor"
"Invoice number" = "invoice_no"
"Invoice Date" = "invoice_date"
"Taxable Value (₹)" = "taxable_value"
"Integrated Tax(₹)" = "igst"
"Central Tax(₹)" = "cgst"
"State/UT Tax(₹)" = "sgst"
"""
HEADER = ["Inv No", "Date", "Client", "Brand", "Value"]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_folder(tmp_path_factory.mktemp("template"))


def book(
    path: Path, sheets: dict[str, list[list[Any]]], bold: tuple[str, ...] = (), merged: str = ""
) -> Path:
    out = Workbook()
    for title, lines in sheets.items():
        sheet = out.create_sheet(title)
        for line in lines:
            sheet.append(line)
            if line and line[0] in bold:
                sheet.cell(sheet.max_row, 1).font = Font(bold=True)
        if merged:
            sheet.merge_cells(merged)
    out.remove(out.worksheets[0])
    out.save(path)
    return path


def load(root: Path, path: Path, kind: str, profile: Any = None, *, swap: bool = False) -> str:
    run, config = Run("ingest", {}, root), load_config(root)
    if kind == "bank":
        return "\n".join(ingest_bank(run, config, "acme", path, profile, swap=swap).lines)
    return "\n".join(ingest_source(run, config, "acme", path, kind, profile, swap=swap).lines)


def sales_profile() -> Profile:
    return parse_profile("sales_only", SALES, DATA_FOLDER)


def invoice(n: int, day: object, value: object = 100, brand: str = "Alpha") -> list[Any]:
    return [f"S/{n}", day, "Orchid Systems", brand, value]


def test_an_xls_trial_balance_keeps_its_groups_and_the_side_of_each_figure(root: Path) -> None:
    load(root, XLS, "trial_balance")

    assert rows(root, FIGURES) == [
        ("Share Capital", 0, 500000), ("Cash", 620000, 0), ("Software Sales", 0, 120000)
    ]  # fmt: skip
    assert rows(root, FINDINGS) == []


def test_one_closing_balance_column_with_dr_and_cr_in_the_text(root: Path, tmp_path: Path) -> None:
    lines = [
        ["Acme Synthetic Private Limited"], ["Trial Balance (Rs. in Rupees)"],
        ["1-Apr-24 to 31-Mar-25"], ["Particulars", "Closing"], [None, "Balance"],
        ["Assets", "900.00 Dr"], ["Cash", "900.00 Dr"], ["Sales", "900.00 Cr"],
        ["Software Sales", "900.00 Cr"],
    ]  # fmt: skip
    load(root, book(tmp_path / "tb.xlsx", {"TB": lines}, ("Assets", "Sales")), "trial_balance")

    assert rows(root, FIGURES) == [("Cash", 900, 0), ("Software Sales", 0, 900)]


def test_a_trial_balance_with_no_group_and_no_side_is_held(root: Path, tmp_path: Path) -> None:
    lines = [
        ["Trial Balance (Rs. in Rupees)"], ["1-Apr-2024 to 31-Mar-2025"],
        ["Particulars", "Closing"], [None, "Balance"], ["Cash", 900], ["Software Sales", 900],
    ]  # fmt: skip
    load(root, book(tmp_path / "tb.xlsx", {"TB": lines}), "trial_balance")

    assert {("no_groups",), ("no_credit",)} <= set(rows(root, FINDINGS))
    assert rows(root, "SELECT status FROM source_files") == [("held",)]


def test_ledger_vouchers_as_tally_prints_them(root: Path, tmp_path: Path) -> None:
    """The ledger above the header, a dated opening row, and To/By before each particulars."""
    day = datetime(2024, 5, 3)
    lines = [
        ["Acme Synthetic Private Limited"], ["Ledger: Orchid Systems"],
        ["1-Apr-24 to 31-Mar-25 (Rs. in Rupees)"],
        ["Date", "Particulars", None, "Vch Type", "Vch No.", "Debit", "Credit"],
        [datetime(2024, 4, 1), "To", "Opening Balance", None, None, 200, None],
        [day, "To", "Software Sales", "Sales", "1", 300, None],
        [None, "By", "Closing Balance", None, None, None, 500],
    ]  # fmt: skip
    path = book(tmp_path / "lv.xlsx", {"Orchid": lines}, merged="B4:C4")
    load(root, path, "ledger_vouchers")

    assert rows(root, "SELECT ledger, particulars, debit, credit FROM ledger_entries") == [
        ("Orchid Systems", "Software Sales", 300, 0)
    ]


def test_a_sales_only_workbook_with_a_sheet_per_year(root: Path, tmp_path: Path) -> None:
    sheets = {
        "Cover": [["Sales registers"]],
        "FY24": [HEADER, invoice(1, "10/05/2023"), ["Total", None, None, None, 100]],
        "FY25": [HEADER, invoice(1, "10/05/2024", 250), HEADER, invoice(2, "11/05/2024"),
                 ["Total", None, None, None, 300]],
    }  # fmt: skip
    said = load(root, book(tmp_path / "s.xlsx", sheets), "registers", sales_profile())

    assert "sales sheet 'FY24': 1 lines, Rs 100.00; its Total row: Rs 100.00" in said
    assert "sales by invoice date: FY25 Rs 350.00, outside the engagement Rs 100.00" in said
    assert "sheets not read (no matching header): Cover" in said
    assert rows(root, "SELECT finding, difference FROM findings") == [("total_differs", 50)]


def test_unmapped_columns_are_named_and_the_product_line_is_in_the_sales_view(
    root: Path, tmp_path: Path
) -> None:
    lines = [[*HEADER, "Region"], [*invoice(1, "10/05/2024"), "West"]]
    said = load(root, book(tmp_path / "s.xlsx", {"S": lines}), "registers", sales_profile())

    assert "columns not mapped (not stored): 'Region'" in said
    assert rows(root, "SELECT product_line, amount_inr FROM sales_lines") == [("Alpha", 100)]


def test_an_amount_in_rs_that_is_not_the_converted_amount_is_a_finding(
    root: Path, tmp_path: Path
) -> None:
    lines = [
        [*HEADER, "Ccy Amt", "Fx"],
        [*invoice(1, "10/05/2024", 8000), 100, 80],
        [*invoice(2, "11/05/2024", 100), 100, 80],
    ]
    load(root, book(tmp_path / "s.xlsx", {"S": lines}), "registers", sales_profile())

    assert rows(root, "SELECT finding, fin_source FROM findings") == [
        ("converted_amount_differs", "S!3")
    ]


def test_amounts_as_text_and_a_sheet_row_with_a_dr_mark(root: Path, tmp_path: Path) -> None:
    shown = ["₹ 1,00,000.00", "Rs. 2,000", "300.00-", "(250.00)", "500.00 Cr"]
    lines = [HEADER, *(invoice(n, "10/05/2024", v) for n, v in enumerate(shown))]
    load(root, book(tmp_path / "s.xlsx", {"S": lines}), "registers", sales_profile())

    assert rows(root, 'SELECT amount_inr FROM register_lines ORDER BY "row"') == [
        (100000,), (2000,), (-300,), (-250,)
    ]  # fmt: skip
    [(finding, message)] = rows(root, "SELECT finding, message FROM findings")
    assert finding == "row_left_out"
    assert "'500.00 Cr' is marked Cr" in message


def test_dates_typed_month_first_are_asked_about_and_swapped_on_the_answer(
    root: Path, tmp_path: Path
) -> None:
    real = [datetime(2025, day, 5) for day in (1, 2, 3)]
    text = [f"{day}/05/2024" for day in (13, 14, 15)]
    lines = [HEADER, *(invoice(n, day) for n, day in enumerate([*real, *text]))]
    path = book(tmp_path / "s.xlsx", {"S": lines})

    load(root, path, "registers", sales_profile())
    assert ("dates_swapped",) in rows(root, FINDINGS)
    said = load(root, path, "registers", sales_profile(), swap=True)
    assert "day and month of 3 dates swapped (--swap-dates)" in said
    assert "supersedes file_id 1" in said
    assert rows(
        root, "SELECT min(invoice_date), max(invoice_date) FROM register_lines WHERE file_id = 2"
    ) == [(date(2024, 5, 13), date(2025, 5, 3))]


HDFC = [
    ["HDFC BANK Ltd."], ["Account No : 50200012345678   OTHER"],
    ["Statement From : 01/04/2024 To : 30/04/2024"],
    ["Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.",
     "Closing Balance"],
    ["*****"] * 7,
    ["01/04/24", "NEFT IN", "1", "01/04/24", None, 500, 1500],
    ["20/04/24", "CHQ OUT", "2", "20/04/24", 200, None, 1300],
    ["*****"] * 7,
    ["STATEMENT SUMMARY :-"],
    ["Opening Balance", None, "Dr Count", "Cr Count", "Debits", "Credits", "Closing Bal"],
    [1000, None, 1, 1, 200, 500, 1300],
]  # fmt: skip
EDGES = "SELECT opening_balance, closing_balance, line_count, ties FROM bank_statements"


@pytest.mark.parametrize("newest_first", [False, True])
def test_an_hdfc_statement_printed_either_way(
    root: Path, tmp_path: Path, newest_first: bool
) -> None:
    lines = [*HDFC[:5], *reversed(HDFC[5:7]), *HDFC[7:]] if newest_first else HDFC
    said = load(root, book(tmp_path / "h.xlsx", {"S": lines}), "bank")

    assert "columns not mapped (not stored): 'Value Dt'" in said
    assert rows(root, EDGES) == [(1000, 1300, 2, True)]
    assert rows(root, FINDINGS) == []


def test_one_amount_column_with_its_side_beside_it(root: Path, tmp_path: Path) -> None:
    profile = parse_profile(
        "one_amount",
        'kind = "bank"\nbank = "Synthetic"\ndate_format = "%d-%m-%Y"\nunit = 1\n'
        "period = 'Period : (?P<start>\\S+) To (?P<end>\\S+)'\n[columns]\n"
        '"Date" = "date"\n"Details" = "remarks"\n"Amount" = "amount"\n"Side" = "dr_cr"\n'
        '"Balance" = "balance"\n[header]\naccount = \'Account No : (?P<value>\\d+)\'\n',
        DATA_FOLDER,
    )
    lines = [
        ["Account No : 123456789"], ["Period : 01-04-2024 To 30-04-2024"],
        ["Date", "Details", "Amount", "Side", "Balance"],
        ["01-04-2024", "in", 500, "CR", "1,500.00 Cr"], ["02-04-2024", "out", 200, "DR", 1300],
    ]  # fmt: skip
    load(root, book(tmp_path / "b.xlsx", {"S": lines}), "bank", profile)

    assert rows(root, "SELECT debit, credit FROM bank_lines ORDER BY txn_date") == [
        (0, 500), (200, 0)
    ]  # fmt: skip
    assert rows(root, EDGES) == [(1000, 1300, 2, True)]


def test_a_csv_register_and_a_tab_separated_xls_load(root: Path, tmp_path: Path) -> None:
    lines = [HEADER, invoice(1, "10/05/2024", "1200.50")]
    comma, tab = tmp_path / "s.csv", tmp_path / "t.xls"
    comma.write_text("\n".join(",".join(map(str, x)) for x in lines), encoding="utf-8")
    lines[1][0] = "T/1"
    tab.write_text("\n".join("\t".join(map(str, x)) for x in lines), encoding="utf-8")
    load(root, comma, "registers", sales_profile())
    load(root, tab, "registers", sales_profile())

    assert rows(root, "SELECT amount_inr FROM register_lines") == [(Decimal("1200.50"),)] * 2


def test_a_web_page_named_xls_says_what_it_is(root: Path, tmp_path: Path) -> None:
    page = tmp_path / "s.xls"
    page.write_text("<html><table><tr><td>1</td></tr></table></html>", encoding="utf-8")

    with pytest.raises(FileUnreadable, match="a web page saved with a workbook's name"):
        load(root, page, "bank")


def test_e807_lists_the_column_header_below_a_long_title(root: Path, tmp_path: Path) -> None:
    title = [[f"Address line {n}"] for n in range(20)]
    lines = [*title, ["Dt", "Details", "Out", "In"], ["01/04/2024", "Orchid Systems", 5, None]]

    path = book(tmp_path / "b.xlsx", {"S": lines})

    with pytest.raises(LayoutUnknown) as error:
        load(root, path, "bank")
    assert "row 21: Dt | Details | Out | In" in str(error.value)
    assert "Orchid" not in str(error.value)


def test_a_salary_register_with_a_sheet_per_month_loads_its_last_month(
    root: Path, tmp_path: Path
) -> None:
    profile = parse_profile(
        "salary_register",
        'kind = "payroll"\ndate_format = "%b-%Y"\nunit = 1\n'
        "period = 'Salary register (?P<date>\\S+)'\n[columns]\n"
        '"Code" = "employee_code"\n"Name" = "employee_name"\n"Gross" = "gross_salary"\n',
        DATA_FOLDER,
    )
    sheets = {
        month: [[f"Salary register {month}"], ["Code", "Name", "Gross", "PF"], ["E1", "Asha", n, 1]]
        for n, month in ((50, "Apr-2024"), (60, "May-2024"))
    }
    said = load(root, book(tmp_path / "pay.xlsx", sheets), "payroll", profile)

    assert "the last month is loaded as the snapshot (2024-05-31)" in said
    assert "earlier sheets not loaded: Apr-2024" in said
    assert rows(root, "SELECT gross_salary, ctc FROM payroll_lines") == [(60, None)]


def test_a_monthly_gstr2b_from_the_portal_loads(root: Path, tmp_path: Path) -> None:
    amounts = ["Taxable Value (₹)", "Tax Amount", None, None, None]
    sheets = {
        "Read me": [["Financial Year", "2024-25"], ["Tax Period", "April"]],
        "B2B": [
            ["Trade/Legal name", "Invoice details", None, None, None, *amounts],
            [None, "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", None,
             "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)"],
            ["Banyan Traders", "B/7", "Regular", "28/03/2024", 1180, 1000, 180, 0, 0, 0],
        ],
    }  # fmt: skip
    path = book(tmp_path / "2b.xlsx", sheets)
    out = load_workbook(path)
    out["B2B"].merge_cells("B1:E1")
    out["B2B"].merge_cells("G1:J1")
    out.save(path)
    load(root, path, "gst")

    assert rows(root, "SELECT status, period, period_start, period_end FROM source_files") == [
        ("loaded", "FY25", date(2024, 4, 1), date(2024, 4, 30))
    ]
    assert rows(root, "SELECT invoice_no, taxable_value FROM gstr2b_lines") == [("B/7", 1000)]
    assert rows(root, FINDINGS) == []


def test_a_gstr2b_without_a_document_type_or_cess_keeps_signs_and_says_nothing_of_cess(
    root: Path, tmp_path: Path
) -> None:
    header = [
        "Trade/Legal name",
        "Invoice number",
        "Invoice Date",
        "Taxable Value (₹)",
        "Integrated Tax(₹)",
        "Central Tax(₹)",
        "State/UT Tax(₹)",
        "GSTR-1/IFF/GSTR-5 Period",
    ]
    lines = [["Banyan Traders", "B/7", "28/04/2024", 1000, 180, 0, 0, "Apr'24"],
             ["Banyan Traders", "C/1", "29/04/2024", -100, -18, 0, 0, "Apr'24"]]  # fmt: skip
    sheets = {"B2B": [["1-Apr-2024 to 30-Apr-2024"], header, *lines]}
    profile = parse_profile("two_b", GSTR2B)
    shown = load(root, book(tmp_path / "2b.xlsx", sheets), "gst", profile)

    assert rows(root, "SELECT taxable_value, igst, cess FROM gstr2b_lines ORDER BY row") == [
        (1000, 180, None),
        (-100, -18, None),
    ]
    assert "not in the file, left blank: cess, document type" in shown


def test_swap_dates_needs_a_kind_with_dates_to_swap(tmp_path: Path) -> None:
    path = book(tmp_path / "x.xlsx", {"S": [["Code"]]})
    result = fin("ingest", "acme", str(path), "--kind", "payroll", "--swap-dates")

    assert result.exit_code == 2
    assert "--swap-dates needs --kind registers or ledger_vouchers" in plain(result.output)


def test_a_plain_table_takes_its_header_below_a_title(tmp_path: Path) -> None:
    lines = [["Vendor list"], ["Name", "City"], ["Banyan", "Pune"]]
    (table,) = read_tables(book(tmp_path / "v.xlsx", {"S": lines}), str)

    assert [c.name for c in table.columns] == ["name", "city"]


def test_a_folder_leaves_out_lock_files_and_windows_folder_files(tmp_path: Path) -> None:
    for name in ("~$s.xlsx", "Thumbs.db", "desktop.ini", "Icon\r", ".hidden", "s.xlsx"):
        (tmp_path / name).write_bytes(b"x")

    assert [p.name for p in tmp_path.iterdir() if is_document(p)] == ["s.xlsx"]

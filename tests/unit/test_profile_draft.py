"""fin drafts a column profile from a file's own headers (`fin profile propose <co> <file>`): the
ordinary exports load as their kind, a file is read the way its lines say, and what cannot be
drafted is said in one line."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from fin.audit.errors import ProfileDraftInvalid
from fin.db.conn import connect
from fin.diligence.bank_name import bank_named
from fin.extract.draft import drafts
from fin.extract.profiles import DATA_FOLDER, parse_profile
from fin.paths import company_db_path
from tests.engagement_root import engagement_root
from tests.helpers import fin, fin_output, plain

Rows = list[list[Any]]
YEAR = "1-Apr-2024 to 31-Mar-2025"
DAY = date(2024, 6, 3)
BANK = [
    ["Date", "Description", "Reference", "Withdrawal / Debit", "Deposit / Credit", "Balance"],
    [date(2024, 4, 2), "NEFT Orchid", "R1", 300, None, 1300],
    [date(2024, 4, 9), "Receipt Banyan", "R2", None, 500, 800],
    [date(2025, 3, 31), "Interest", "R3", 100, None, 900],
]
LEDGER = ["Date", "Voucher Type", "Voucher No", "Ledger", "Debit", "Credit", "Narration",
          "Reference"]  # fmt: skip
DAY_BOOK = ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    found = engagement_root(tmp_path)
    monkeypatch.setenv("FIN_DATA_DIR", str(found))
    return found


def book(path: Path, sheets: dict[str, Rows] | Rows) -> Path:
    out = Workbook()
    out.remove(out.worksheets[0])
    for title, rows in (sheets if isinstance(sheets, dict) else {"Sheet1": sheets}).items():
        sheet = out.create_sheet(title)
        for row in rows:
            sheet.append(row)
    out.save(path)
    return path


def query(root: Path, sql: str) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def propose(path: Path, *more: str) -> str:
    return fin_output("profile", "propose", "acme", str(path), *more)


def take(path: Path, kind: str, *more: str) -> str:
    """Propose fin's draft, confirm it as the user, and load the file."""
    shown = propose(path, *more)
    names = shown.split("fin profile confirm ")[1].split("`")[0].split()
    fin_output("profile", "confirm", *names)
    return fin_output("ingest", "acme", str(path), "--kind", kind, *more)


def trial_balance(*rows: list[Any], title: str = YEAR) -> Rows:
    head = ["Group", "Sub-Group", "Ledger", "Opening Debit", "Opening Credit", "Debit", "Credit",
            "Closing Debit", "Closing Credit"]  # fmt: skip
    return [["Acme"], [f"Trial Balance, {title}"], [], head, *rows]


BALANCES = (
    ["Sales Accounts", "Sales", "Castings", 0, 0, 0, 900, 0, 900],
    ["Current Assets", "Sundry Debtors", "Orchid Ltd", 0, 0, 900, 0, 900, 0],
    ["Grand Total", None, None, 0, 0, 900, 900, 900, 900],
)


def test_a_trial_balance_with_group_columns_loads_from_the_draft(
    root: Path, tmp_path: Path
) -> None:
    path = book(tmp_path / "TB 24-25.xlsx", trial_balance(*BALANCES))

    shown = propose(path)

    assert "#1 TB 24-25.xlsx: trial_balance, profile tb_24_25" in shown
    assert "nothing loaded" in shown
    assert "  name = Ledger; debit = Closing Debit; credit = Closing Credit; " in shown
    assert "; 4 more are headed by the field's own name\n" in shown
    text = fin_output("profile", "show", "tb_24_25")
    for mapped in (
        '"Ledger" = "name"',
        '"Opening Debit" = "opening_debit"',
        '"Opening Credit" = "opening_credit"',
        '"Closing Debit" = "debit"',
        '"Closing Credit" = "credit"',
    ):
        assert mapped in text
    assert "not mapped: Debit, Credit" in shown
    assert "ledgers 2, debit 900.00, credit 900.00" in shown
    assert "do not tie" not in shown
    assert len(shown) < 1200
    assert query(root, "SELECT count(*) FROM source_files") == [(0,)]
    fin_output("profile", "confirm", "tb_24_25")
    loaded = fin_output("ingest", "acme", str(path), "--kind", "trial_balance")
    assert "2 ledgers in 2 groups, 0 findings" in loaded
    assert query(
        root, "SELECT ledger, group_name, parent_group FROM trial_balance ORDER BY row"
    ) == [
        ("Castings", "Sales", "Sales Accounts"),
        ("Orchid Ltd", "Sundry Debtors", "Current Assets"),
    ]


def test_a_dr_cr_column_gives_the_side_of_one_closing_column(root: Path, tmp_path: Path) -> None:
    rows = [["Acme"], [YEAR], ["Particulars", "Closing Balance", "Dr/Cr"],
            ["Castings", 900, "Cr"], ["Orchid Ltd", 900, "Dr"],
            ["Grand Total", None, None]]  # fmt: skip
    take(book(tmp_path / "tb.xlsx", rows), "trial_balance")

    sql = "SELECT ledger, closing_debit::INT, closing_credit::INT FROM trial_balance ORDER BY row"
    assert query(root, sql) == [("Castings", 0, 900), ("Orchid Ltd", 900, 0)]


def test_a_trial_balance_that_is_another_ones_copy_says_so(root: Path, tmp_path: Path) -> None:
    take(book(tmp_path / "first.xlsx", trial_balance(*BALANCES)), "trial_balance")
    copy = book(tmp_path / "TB 22-23.xlsx", trial_balance(*BALANCES, title=f"copy {YEAR}"))

    out = fin_output("ingest", "acme", str(copy), "--kind", "trial_balance")

    assert "SAME LEDGERS AND BALANCES as first.xlsx (FY25, loaded): ask which year it is" in out


def test_a_flat_ledger_export_loads_each_line_on_its_ledger(root: Path, tmp_path: Path) -> None:
    rows = [[f"Ledger vouchers {YEAR}"], LEDGER,
            [DAY, "Sales", "S1", "Orchid Ltd", 118, None, "Castings sold", "INV/1"],
            [DAY, "Sales", "S1", "Castings", None, 100, "Castings sold", "INV/1"],
            [DAY, "Sales", "S1", "Output GST", None, 18, "Castings sold", "INV/1"],
            [date(2025, 3, 31), "Journal", "J1", "Rent", 5, 5, None, None],
            ["Total", None, None, None, 123, 123, None, None]]  # fmt: skip
    out = take(book(tmp_path / "ledger.xlsx", rows), "ledger_vouchers")

    assert "4 lines in 4 ledgers" in out
    sql = "SELECT ledger, particulars, narration, reference FROM ledger_entries " \
          "WHERE voucher_no = 'S1' ORDER BY row"  # fmt: skip
    assert query(root, sql) == [
        ("Orchid Ltd", None, "Castings sold", "INV/1"),
        ("Castings", "Orchid Ltd", "Castings sold", "INV/1"),
        ("Output GST", "Orchid Ltd", "Castings sold", "INV/1"),
    ]
    assert query(root, "SELECT count(*) FROM findings") == [(0,)]


def day_book(path: Path, vouchers: int, legs: bool) -> Path:
    rows: Rows = [["Acme"], ["Day Book"], [YEAR], DAY_BOOK]
    for n in range(vouchers):
        rows.append([DAY, "Orchid Ltd", "Sales", f"S{n}", 100, None])
        if legs:
            rows += [[None, "Castings", None, None, None, 100], [None, "(dispatched)"]]
    return book(path, rows)


def test_a_day_book_with_its_legs_loads_as_vouchers(root: Path, tmp_path: Path) -> None:
    out = take(day_book(tmp_path / "daybook.xlsx", 5, legs=True), "ledger_vouchers")

    assert "10 lines in 2 ledgers" in out
    sql = "SELECT DISTINCT ledger, particulars, narration, voucher_no FROM ledger_entries " \
          "WHERE voucher_no = 'S3' ORDER BY ledger"  # fmt: skip
    assert query(root, sql) == [
        ("Castings", "Orchid Ltd", "(dispatched)", "S3"),
        ("Orchid Ltd", "Castings", "(dispatched)", "S3"),
    ]


def test_a_day_book_without_its_legs_is_one_message(root: Path, tmp_path: Path) -> None:
    out = take(day_book(tmp_path / "daybook.xlsx", 40, legs=False), "ledger_vouchers")

    assert "held as source file_id 1" in out
    assert query(root, "SELECT finding FROM findings") == [("day_book_one_sided",)]
    assert query(root, "SELECT count(*) FROM ledger_entries") == [(0,)]


def test_one_layout_of_two_banks_is_each_banks_own(root: Path, tmp_path: Path) -> None:
    lines = [["Accounts of Acme"], [f"Period {YEAR}"]]
    rows = [*BANK[:1], [date(2024, 4, 2), "Fee", "R1", 100, None, 900],
            [date(2025, 3, 31), "Receipt", "R2", None, 50, 950]]  # fmt: skip
    first = [["Kelmora Bank - Statement"], ["Account No. XXXXXX3040"], *lines, *rows]
    other = [["Tavrin Bank - Statement"], ["Account No. XXXXXX5518"], *lines, *rows]
    take(book(tmp_path / "a.xlsx", first), "bank")
    fin_output("ingest", "acme", str(book(tmp_path / "b.xlsx", other)), "--kind", "bank")

    sql = "SELECT bank, ties, closing_balance::INT FROM bank_statements ORDER BY file_id"
    assert query(root, sql) == [("Kelmora Bank", True, 950), ("Tavrin Bank", True, 950)]


def test_an_amount_owed_is_stored_negative_and_ties(root: Path, tmp_path: Path) -> None:
    lines = [["Kelmora Bank - Cash credit"], ["Account No. XXXXXX5518"], [f"Period {YEAR}"]]
    out = take(book(tmp_path / "cc.xlsx", [*lines, *BANK]), "bank")

    assert "its balance is what is owed" in out
    sql = "SELECT opening_balance::INT, closing_balance::INT, ties FROM bank_statements"
    assert query(root, sql) == [(-1000, -900, True)]
    assert query(root, "SELECT balance::INT FROM bank_lines ORDER BY row") == [
        (-1300,), (-800,), (-900,)
    ]  # fmt: skip
    assert query(root, "SELECT count(*) FROM findings") == [(0,)]


def test_a_payroll_file_with_no_date_loads_as_on_the_users(root: Path, tmp_path: Path) -> None:
    rows = [["Emp Code", "Name", "Dept", "DOJ", "DOL", "Total Gross"],
            ["E1", "Asha Pillai", "Works", date(2020, 1, 1), None, 600000],
            ["TOTAL", None, None, None, None, 600000],
            ["Headcount paid", None, None, None, None, 1]]  # fmt: skip
    path = book(tmp_path / "payroll.xlsx", rows)
    assert "--as-on YYYY-MM-DD" in " ".join(
        fin_output("profile", "propose", "acme", str(path), code=2).split()
    )

    out = take(path, "payroll", "--as-on", "2025-03-31")

    assert "loaded as source file_id 1 (payroll FY25" in out
    assert query(root, "SELECT count(*), min(snapshot_date)::VARCHAR FROM payroll_lines") == [
        (1, "2025-03-31")
    ]


def test_a_workbook_of_two_returns_is_two_profiles_and_two_loads(
    root: Path, tmp_path: Path
) -> None:
    sales = [[YEAR], ["Return Period", "Net Taxable", "IGST", "CGST", "SGST"],
             ["Apr-24", 1000, 0, 90, 90]]  # fmt: skip
    summary = [[YEAR], ["Period", "3.1(a) Outward taxable", "Output IGST", "Output CGST",
                        "Output SGST", "4(A) ITC IGST", "4(A) ITC CGST", "4(A) ITC SGST"],
               ["Apr-24", 1000, 0, 90, 90, 10, 20, 20]]  # fmt: skip
    path = book(tmp_path / "gst.xlsx", {"GSTR-1": sales, "GSTR-3B": summary})

    out = take(path, "gst")

    assert "not in the file, left blank: cess, paid cash, paid credit, rcm liability" in out
    sql = "SELECT return_type, taxable_value::INT, itc::INT, cess FROM gst_returns ORDER BY 1"
    assert query(root, sql) == [("gstr1", 1000, None, None), ("gstr3b", 1000, 50, None)]


def test_a_fixed_asset_register_with_a_sheet_a_year_loads_each(root: Path, tmp_path: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE engagement SET periods = 'FY24,FY25'")
    head = ["Asset No", "Block", "Useful Life (yrs)", "Opening Gross", "Additions", "Dep for year"]
    sheets = {
        f"FAR {day[-4:]}": [
            [f"As on {day}"],
            head,
            ["A1", "Plant", "n.a.", 100, 0, 10],
        ]
        for day in ("31.03.2024", "31.03.2025")
    }
    out = take(book(tmp_path / "far.xlsx", sheets), "fixed_assets")

    assert "not in the file, left blank: accumulated, disposals, put to use" in out
    sql = "SELECT period, status FROM source_files ORDER BY period"
    assert query(root, sql) == [("FY24", "loaded"), ("FY25", "loaded")]


def test_a_stock_statement_and_an_order_book_load_without_what_they_lack(
    root: Path, tmp_path: Path
) -> None:
    stock = [["Stock as at 31-Mar-2025"], ["Item Code", "Category", "UOM", "Quantity", "Value"],
             ["AC-1", "Finished Goods", "Nos", 5, 500], ["Total", None, None, 5, 500]]  # fmt: skip
    orders = [["Order book as at 31-Mar-2025"],
              ["Customer Code", "Customer Name", "PO No", "Order Value"],
              ["C1", "Orchid Ltd", "PO-1", 900], ["Total", None, None, 900]]  # fmt: skip
    take(book(tmp_path / "stock.xlsx", stock), "stock")
    take(book(tmp_path / "orders.xlsx", orders), "orderbook")

    sql = "SELECT closing_quantity::INT, closing_value::INT, opening_value FROM stock_lines"
    assert query(root, sql) == [(5, 500, None)]
    assert query(root, "SELECT order_no, billed FROM orderbook_lines") == [("PO-1", None)]
    assert query(root, "SELECT count(*) FROM findings WHERE check_name = 'not_read'") == [(0,)]


def test_a_register_maps_booking_dispatch_and_reference(root: Path, tmp_path: Path) -> None:
    sales = [["InvoiceNumber", "InvoiceDate", "Customer Name", "GSTIN", "Amount INR", "GST",
              "LR / Dispatch Date", "Against Invoice"],
             ["S1", DAY, "Orchid Ltd", "29AAAAA0000A1Z5", 100, 18, DAY, None]]  # fmt: skip
    purchase = [["Bill No", "Bill Dt", "Vendor", "Basic Amount", "Booked On", "GRN Date",
                 "Item Group"],
                ["B1", DAY, "Banyan Traders", 60, date(2024, 6, 9), DAY, "Steel"]]  # fmt: skip
    take(book(tmp_path / "register.xlsx", {"Sales": sales, "Purchase": purchase}), "registers")

    sql = "SELECT kind, gst_total::INT, booked_on::VARCHAR, dispatched_on::VARCHAR, category, " \
          "gstin FROM register_lines ORDER BY kind DESC"  # fmt: skip
    assert query(root, sql) == [
        ("sales", 18, None, "2024-06-03", None, "29AAAAA0000A1Z5"),
        ("purchase", None, "2024-06-09", None, "Steel", None),
    ]


def test_many_rows_of_one_problem_are_one_finding(root: Path, tmp_path: Path) -> None:
    head = ["Invoice No", "Invoice Date", "Customer", "Amount INR"]
    bad = [[f"S{n}", "soon", "Orchid Ltd", 100] for n in range(30)]
    rows = [head, ["S99", DAY, "Orchid Ltd", 100], *bad]
    out = take(book(tmp_path / "sales.xlsx", rows), "registers")

    assert "30 rows or cells not read as filed" in out
    [(message,)] = query(root, "SELECT message FROM findings WHERE check_name = 'not_read'")
    assert message.startswith("30 times (Sheet1!3, Sheet1!4,")
    assert "and 22 more" in message


def test_the_same_mapping_is_not_proposed_twice(root: Path, tmp_path: Path) -> None:
    first = book(tmp_path / "a.xlsx", trial_balance(*BALANCES))
    second = book(tmp_path / "b.xlsx", trial_balance(*BALANCES[:2], title=f"Works {YEAR}"))
    out = fin_output("profile", "propose", "acme", str(first), str(first))
    assert "mapped already by a (#1, proposed): a.xlsx" in out
    assert "#2 b.xlsx: trial_balance, profile b" in propose(second)


def test_a_better_profile_replaces_the_held_copy_and_a_delete_takes_both(
    root: Path, tmp_path: Path
) -> None:
    rows = [["Invoice No", "Invoice Date", "Customer", "Amount INR", "Kind"],
            ["S1", DAY, "Orchid Ltd", 100, "x"], [None, None, "carried", 100, None]]  # fmt: skip
    path = book(tmp_path / "sales.xlsx", rows)
    assert "held as source file_id 1" in take(path, "registers")
    better = tmp_path / "better.toml"
    text = drafts(path)[0].text.replace("skip = []", 'skip = ["carried"]')
    better.write_text(text, encoding="utf-8")
    propose(path, "--kind", "registers", "--from", str(better))
    fin_output("profile", "confirm", "better")

    out = fin_output("ingest", "acme", str(path), "--kind", "registers", "--profile", "better")

    assert "supersedes file_id 1" in out
    assert query(root, "SELECT file_id, status FROM source_files ORDER BY 1") == [
        (1, "superseded"), (2, "loaded")
    ]  # fmt: skip
    fin_output("document", "delete-source", "acme", "2")
    assert query(root, "SELECT count(*) FROM source_files") == [(0,)]


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ([["Customer", "Not due", "0-30", "31-60"], ["Orchid Ltd", 1, 2, 3]], "reads as an ageing"),
        ([["Particulars", "Note", "Amount in 2025"], ["Cash", 1, 2]], "nearest is"),
        ([["alpha", "beta", "gamma"], [1, 2, 3]], "no row of it has headers fin knows"),
    ],
)
def test_what_cannot_be_drafted_is_said_in_one_line(
    root: Path, tmp_path: Path, rows: Rows, why: str
) -> None:
    out = fin_output("profile", "propose", "acme", str(book(tmp_path / "x.xlsx", rows)), code=2)
    assert "E106" in out
    assert why in out
    assert len(out) < 900


def test_a_pdf_is_mapped_with_a_draft_of_ones_own(tmp_path: Path) -> None:
    with pytest.raises(ProfileDraftInvalid, match="--from"):
        drafts(tmp_path / "statement.pdf")


def test_a_profile_with_its_sides_crossed_does_not_tie_as_owed(root: Path, tmp_path: Path) -> None:
    lines = [["Kelmora Bank - Cash credit"], ["Account No. XXXXXX5518"], [f"Period {YEAR}"]]
    path = book(tmp_path / "current.xlsx", [*lines, *BANK])
    text = drafts(path)[0].text.replace('"credit"', '"x"').replace('"debit"', '"credit"')
    crossed = tmp_path / "crossed.toml"
    crossed.write_text(text.replace('"x"', '"debit"'), encoding="utf-8")

    out = propose(path, "--kind", "bank", "--from", str(crossed))

    assert "what is owed" not in out


def test_a_party_called_total_is_no_total_row(root: Path, tmp_path: Path) -> None:
    orders = [["Order book as at 31-Mar-2025"],
              ["Customer Code", "Customer Name", "PO No", "Order Value"],
              ["C1", "Total (India) Ltd", "PO-1", 900],
              ["Total for 2024-25", None, None, 900]]  # fmt: skip
    take(book(tmp_path / "orders.xlsx", orders), "orderbook")

    assert query(root, "SELECT order_no, value::INT FROM orderbook_lines") == [("PO-1", 900)]


def test_a_total_over_blank_figures_says_how_many_rows_lack_one(root: Path, tmp_path: Path) -> None:
    stock = [["Stock as at 31-Mar-2025"], ["Item Code", "Category", "UOM", "Quantity", "Value"],
             ["AC-1", "Goods", "Nos", 5, 500], ["AC-2", "Goods", "Nos", 5, None]]  # fmt: skip

    shown = propose(book(tmp_path / "stock.xlsx", stock))

    assert "closing value 500.00, rows with no closing value 1" in shown


def test_a_workbook_whose_second_return_cannot_load_stores_no_profile(
    root: Path, tmp_path: Path
) -> None:
    head = ["Return Period", "Net Taxable", "IGST", "CGST", "SGST"]
    first = [[YEAR], head, ["Apr-24", 1000, 0, 90, 90]]
    second = [["1-Apr-2019 to 31-Mar-2020"], [*head, "Total ITC"],
              ["Apr-19", 1000, 0, 90, 90, 50]]  # fmt: skip
    path = book(tmp_path / "gst.xlsx", {"GSTR-1": first, "GSTR-3B": second})

    assert "E808" in fin_output("profile", "propose", "acme", str(path), code=2)
    assert "gst" not in fin_output("profile", "list", "--status", "proposed")


@pytest.mark.parametrize(
    ("line", "bank"),
    [
        ("Bank of Baroda - Statement", "Bank of Baroda"),
        ("Punjab & Sind Bank", "Punjab & Sind Bank"),
        ("Bank Statement", "Kelmora Bank"),
    ],
)
def test_the_bank_is_the_one_its_line_names(line: str, bank: str) -> None:
    text = 'kind = "bank"\nbank = "Kelmora Bank"\nunit = 1\n[columns]\n"Date" = "date"\n' \
           '"Details" = "remarks"\n"Amount" = "amount"\n"Balance" = "balance"\n'  # fmt: skip
    profile = parse_profile("kelmora", text, DATA_FOLDER)

    assert bank_named([line], profile) == bank


def test_sales_and_purchase_sheets_with_the_same_headers_are_told_by_their_names(
    root: Path, tmp_path: Path
) -> None:
    head = ["Invoice No", "Invoice Date", "Party Name", "Amount INR"]
    sheets = {
        "Sales": [head, ["S1", DAY, "Orchid", 500]],
        "Purchase": [head, ["P1", DAY, "Banyan", 300]],
    }
    take(book(tmp_path / "registers.xlsx", sheets), "registers")

    assert query(root, "SELECT kind, amount_inr::INT FROM register_lines ORDER BY kind") == [
        ("purchase", 300),
        ("sales", 500),
    ]


def test_a_statement_that_prints_its_own_sign_is_not_turned(root: Path, tmp_path: Path) -> None:
    lines = [["Kelmora Bank"], ["Account No. XXXXXX5518"], [f"Period {YEAR}"]]
    rows = [BANK[0], [date(2024, 4, 2), "Fee", "R1", 300, None, 100],
            [date(2025, 3, 31), "Receipt", "R2", None, 500, -400]]  # fmt: skip
    out = take(book(tmp_path / "bank.xlsx", [*lines, *rows]), "bank")

    assert "what is owed" not in out
    assert query(root, "SELECT closing_balance::INT, ties FROM bank_statements") == [(-400, False)]


def test_a_current_account_that_ties_only_reversed_is_a_finding(root: Path, tmp_path: Path) -> None:
    lines = [["HDFC Bank Statement"], ["Account No. XXXXXX5518"], [f"Period {YEAR}"]]
    take(book(tmp_path / "bank.xlsx", [*lines, *BANK]), "bank")

    assert query(root, "SELECT bank, ties FROM bank_statements") == [("HDFC Bank", False)]


def test_an_unnamed_sheet_with_input_credit_is_one_return(tmp_path: Path) -> None:
    rows = [[YEAR], ["Month", "Taxable Value", "IGST", "CGST", "SGST", "Total ITC"],
            ["Apr-2024", 100, 18, 0, 0, 5]]  # fmt: skip
    assert ['gst_return = "gstr3b"' in d.text for d in drafts(book(tmp_path / "g.xlsx", rows))] == [
        True
    ]


def test_a_two_column_trial_balance_is_drafted(tmp_path: Path) -> None:
    rows = [[YEAR], ["Ledger", "Closing Balance"], ["Rent", "100.00 Dr"], ["Cash", "100.00 Cr"]]
    (found,) = drafts(book(tmp_path / "tb.xlsx", rows))
    assert found.kind == "trial_balance"


def test_a_party_called_total_with_numbers_for_codes_is_an_order(tmp_path: Path) -> None:
    rows = [["Order book as at 31-Mar-2025"], ["Customer Name", "PO No", "Order Value"],
            ["Total (India) Ltd", 4401, 900], ["Total for March", None, 900]]  # fmt: skip
    (found,) = drafts(book(tmp_path / "orders.xlsx", rows), "orderbook")
    assert "India" not in found.text
    assert "Total for March" in found.text


def test_a_2b_with_one_total_a_supplier_is_drafted_and_loads(root: Path, tmp_path: Path) -> None:
    head = [["GST returns summary FY2024-25 (Rs)"], []]
    months = ["Month", "Taxable value", "CGST", "SGST", "IGST"]
    supplier = ["Supplier GSTIN", "Supplier Name", "Taxable value", "CGST", "SGST", "IGST"]
    path = book(
        tmp_path / "gst.xlsx",
        {
            "GSTR-1": [*head, months, ["Apr-2024", 1000, 90, 90, 0]],
            "GSTR-2B": [*head, ["Month", "CGST", "SGST", "IGST"], ["Apr-2024", 9, 9, 0]],
            "GSTR-2B Supplier-wise": [*head, supplier, ["27AAAAA0000A1Z5", "Alder", 400, 0, 0, 72],
                                      ["Total", None, 400, 0, 0, 72]],
        },
    )  # fmt: skip

    said = propose(path)
    assert "gstr1" in said
    assert "suppliers 1" in said
    assert "sheets no profile above reads: GSTR-2B" in said
    fin_output("profile", "confirm", "1", "2")
    fin_output("ingest", "acme", str(path), "--kind", "gst")
    assert query(
        root,
        "SELECT invoice_no, document_type, invoice_date, taxable_value, igst FROM gstr2b_lines",
    ) == [("supplier total", "supplier total", date(2025, 3, 31), 400, 72)]


def test_an_unknown_kind_is_a_usage_error(tmp_path: Path) -> None:
    result = fin("profile", "propose", "acme", str(tmp_path / "x.xlsx"), "--kind", "gstr2b")

    assert result.exit_code == 2
    assert "--kind takes" in plain(result.output)

"""Registers (fin.diligence.registers): a synthetic billing-system workbook loads with sheet!row
lineage and masked names; a planted duplicate invoice is a finding, not a failure; what cannot load
is refused with its code and nothing is loaded."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from fin.audit.errors import LayoutUnknown
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence.sources import ingest_source, stub_note
from fin.extract.profiles import parse_profile
from fin.paths import company_db_path
from tests.engagement_root import engagement_folder
from tests.helpers import in_findings, rows
from tests.register_fixtures import HANDLERS, sales_line, write_registers
from tests.tally_fixtures import CUSTOMERS, VENDORS, write_trial_balance

REAL_NAMES = (*CUSTOMERS, *VENDORS, *HANDLERS)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with company acme and an open engagement for FY25 (made once)."""
    return engagement_folder(tmp_path_factory.mktemp("template"))


def load(root: Path, path: Path, profile: str | None = None) -> list[str]:
    run = Run("ingest", {}, root)
    return ingest_source(run, load_config(root), "acme", path, "registers", profile).lines


def test_registers_load_with_lineage_and_the_starred_fields_masked(
    root: Path, tmp_path: Path
) -> None:
    lines = load(root, write_registers(tmp_path / "reg.xlsx"))

    assert lines[0] == "loaded as source file_id 1 (registers FY25, profile billing_registers)"
    assert lines[1].startswith(
        "registers FY25 (2024-05-11 to 2024-06-02): 3 sales lines, 2 purchase lines, "
        "6 names newly masked, 0 findings"
    )
    assert rows(
        root, "SELECT s.kind, s.period, s.basis, s.status, s.profile, s.period_start, s.period_end "
        "FROM source_files s"
    ) == [("registers", "FY25", "audited", "loaded", "billing_registers",
           date(2024, 5, 11), date(2024, 6, 2))]  # fmt: skip
    assert rows(
        root,
        "SELECT sheet, \"row\", kind, invoice_no, customer, vendor, handler, submitted_by, "
        "amount_inr, currency, purchase_id FROM register_lines ORDER BY sheet DESC, \"row\"",
    )[:2] == [
        ("Sales Register", 2, "sales", "INV-1001", "CUST-0001", None, "USER-0001", "USER-0002",
         120000, "INR", "P1"),
        ("Sales Register", 3, "sales", "INV-1002", "CUST-0002", None, "USER-0001", "USER-0002",
         80000, "INR", None),
    ]  # fmt: skip
    assert rows(
        root,
        "SELECT vendor, amount_inr FROM register_lines WHERE kind = 'purchase' ORDER BY \"row\"",
    ) == [("VEND-0001", 90000), ("VEND-0002", 40000)]
    starred = " ".join(
        str(r)
        for r in rows(root, "SELECT customer, vendor, handler, submitted_by FROM register_lines")
    )
    for name in REAL_NAMES:
        assert name not in starred
        assert name not in " ".join(lines)
    stored = " ".join(str(r) for r in rows(root, "SELECT * FROM register_lines"))
    assert f"Licence for {CUSTOMERS[0]}" in stored
    assert rows(root, "SELECT count(*) FROM mask_values") == [(6,)]
    usd = rows(
        root,
        'SELECT currency, currency_rate, amount, amount_inr FROM register_lines WHERE "row" = 4 '
        "AND kind = 'sales'",
    )
    assert [tuple(float(x) if x != "USD" else x for x in r) for r in usd] == [
        ("USD", 80.0, 2000.0, 160000.0)
    ]


def test_a_planted_duplicate_invoice_is_a_finding_and_both_rows_stay(
    root: Path, tmp_path: Path
) -> None:
    lines = load(root, write_registers(tmp_path / "reg.xlsx", duplicate=True))

    assert "2 findings" in lines[1]
    assert "2 invoice numbers are repeated" in " ".join(lines)
    found = rows(
        root,
        "SELECT check_name, finding, statement, period, label, fin_value, difference, fin_source, "
        "other_source, status, file_id FROM findings ORDER BY finding_id",
    )
    assert [(f[0], f[1], f[2], f[3], f[4], f[7], f[8], f[9], f[10]) for f in found] == [
        ("register_duplicate_invoice", "duplicate_invoice_no", "sales_register", "FY25",
         "INV-1002 (Sales Register!5)", "Sales Register!5", "Sales Register!3", "open", 1),
        ("register_duplicate_invoice", "duplicate_invoice_no", "purchase_register", "FY25",
         "VEND-0001 PINV-71 (Purchase Register!4)", "Purchase Register!4",
         "Purchase Register!2", "open", 1),
    ]  # fmt: skip
    assert [(float(f[5]), float(f[6])) for f in found] == [(80000.0, 80000.0), (90000.0, 90000.0)]
    assert rows(root, "SELECT count(*) FROM register_lines") == [(7,)]
    message = rows(root, "SELECT message FROM findings ORDER BY finding_id")[0][0]
    assert "'INV-1002' is on Sales Register!3 and again on Sales Register!5" in message


def test_the_same_purchase_number_from_another_vendor_is_not_a_duplicate(
    root: Path, tmp_path: Path
) -> None:
    lines = load(root, write_registers(tmp_path / "reg.xlsx", same_number_other_vendor=True))

    assert "0 findings" in lines[1]
    assert rows(root, "SELECT count(*) FROM findings") == [(0,)]


def test_lines_outside_the_engagement_are_loaded_and_counted(root: Path, tmp_path: Path) -> None:
    late = sales_line(9, CUSTOMERS[0], 1000, **{"Invoice Date": "05-06-2025"})
    lines = load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=[late]))

    assert "(registers FY25-FY26, profile billing_registers)" in lines[0]
    assert "1 lines have an invoice date outside the engagement's periods" in " ".join(lines)
    assert rows(root, "SELECT count(*) FROM register_lines") == [(6,)]


def test_a_layout_no_profile_reads_is_e807_and_lists_headers_not_rows(
    root: Path, tmp_path: Path
) -> None:
    only_sales = write_registers(tmp_path / "s.xlsx", sheets=("sales",))
    book = load_workbook(only_sales)
    book.worksheets[0]["S1"] = "Value (INR)"
    book.save(only_sales)
    with pytest.raises(LayoutUnknown) as error:
        load(root, only_sales)
    message = str(error.value)
    assert message.startswith("E807: s.xlsx: no registers column profile matches its headers")
    assert "Bill Id" in message
    for name in REAL_NAMES:
        assert name not in message
    with pytest.raises(LayoutUnknown, match="reads trial_balance, not registers"):
        load(root, only_sales, "tally_trial_balance")
    with pytest.raises(LayoutUnknown):
        load(root, write_trial_balance(tmp_path / "tb.xlsx"))
    assert rows(root, "SELECT count(*) FROM source_files") == [(0,)]


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"Invoice Date": "2024/05/11"}, "invoice date: '2024/05/11' is not a date"),
        ({"Invoice No": None}, "no invoice no on this sales register row"),
        ({"Customer Name": None}, "no customer on this sales register row"),
        ({"Amount in Rs": None}, "no Amount in Rs on this sales register row"),
    ],
)
def test_a_row_that_is_not_an_invoice_line_is_left_out_with_a_finding(
    root: Path, tmp_path: Path, over: dict[str, Any], why: str
) -> None:
    bad = sales_line(5, CUSTOMERS[0], 1000, **over)
    lines = load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=[bad]))

    assert "3 sales lines, 2 purchase lines" in lines[1]
    assert "1 rows or cells not read as filed" in " ".join(lines)
    [(finding, label, message, status)] = rows(
        root, "SELECT finding, label, message, status FROM findings WHERE check_name = 'not_read'"
    )
    assert (finding, label, status) == ("row_left_out", "Sales Register!5", "open")
    assert message.startswith("reg.xlsx Sales Register!5")
    assert why in message
    assert rows(root, 'SELECT count(*) FROM register_lines WHERE "row" = 5') == [(0,)]
    assert rows(root, "SELECT fin_printed FROM findings WHERE check_name = 'not_read'") == [(None,)]
    assert in_findings(root, (*CUSTOMERS, *VENDORS)) == []


@pytest.mark.parametrize(
    ("over", "field", "why"),
    [
        ({"Service Start Date": "soon"}, "service_start", "service start: 'soon' is not a date"),
        ({"Quantity": "two"}, "quantity", "quantity: 'two' is not a number"),
    ],
)
def test_a_cell_fin_cannot_read_is_stored_blank_with_a_finding(
    root: Path, tmp_path: Path, over: dict[str, Any], field: str, why: str
) -> None:
    bad = sales_line(5, CUSTOMERS[0], 1000, **over)
    load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=[bad]))

    assert rows(root, f'SELECT {field} FROM register_lines WHERE "row" = 5') == [(None,)]
    [(finding, printed, message)] = rows(
        root, "SELECT finding, fin_printed, message FROM findings WHERE check_name = 'not_read'"
    )
    assert finding == "cell_not_read"
    assert printed is None
    assert why in message


def test_an_invoice_filed_again_is_one_finding(root: Path, tmp_path: Path) -> None:
    again = [sales_line(2, CUSTOMERS[1], 80000), sales_line(2, CUSTOMERS[1], 80000)]
    lines = load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=again))

    assert "1 findings" in lines[1]
    [(source, stake, message)] = rows(root, "SELECT fin_source, fin_value, message FROM findings")
    assert (source, stake) == ("Sales Register!5", 160000)
    assert "again on Sales Register!5, Sales Register!6" in message


def test_an_invoice_of_several_lines_is_no_finding(root: Path, tmp_path: Path) -> None:
    more = [
        sales_line(2, CUSTOMERS[1], 5000, Product="Training"),
        sales_line(2, CUSTOMERS[1], 80000, Product="Hosting"),
        sales_line(2, CUSTOMERS[1], 80000, **{"Invoice Date": "12-05-2023"}),
    ]
    lines = load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=more))

    assert "6 sales lines" in lines[1]
    assert rows(root, "SELECT count(*) FROM findings") == [(0,)]


def test_an_invoice_number_under_another_customer_is_a_finding(root: Path, tmp_path: Path) -> None:
    other = sales_line(2, CUSTOMERS[0], 7000)
    load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=[other]))

    assert rows(root, "SELECT finding, fin_value FROM findings") == [("duplicate_invoice_no", 7000)]


def test_a_dated_invoice_named_total_is_a_line_and_an_undated_total_row_is_not(
    root: Path, tmp_path: Path
) -> None:
    named = sales_line(7, CUSTOMERS[0], 500, Product="Total", **{"Customer Name": "Total"})
    lines = load(root, write_registers(tmp_path / "reg.xlsx", sales_extra=[named]))

    assert "4 sales lines, 2 purchase lines" in lines[1]


def stub_engagement(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE engagement SET stub = 'FY26-YTD-SEP', stub_start = DATE '2025-04-01', "
            "stub_end = DATE '2025-09-30'"
        )


def test_a_register_that_reaches_into_the_stub_is_not_called_the_stub(
    root: Path, tmp_path: Path
) -> None:
    stub_engagement(root)
    later = sales_line(9, CUSTOMERS[0], 50000, **{"Invoice Date": "15-06-2025"})

    lines = load(root, write_registers(tmp_path / "span.xlsx", sales_extra=[later]))

    assert lines[0] == (
        "loaded as source file_id 1 (registers FY25-FY26, profile billing_registers); "
        "reaches into the stub FY26-YTD-SEP: unaudited management accounts"
    )
    assert rows(root, "SELECT period, basis FROM source_files") == [("FY25-FY26", "unaudited")]


def test_a_file_is_the_stub_only_when_every_date_is_in_it() -> None:
    stub = {"stub": "FY26-YTD-SEP", "stub_start": date(2025, 4, 1), "stub_end": date(2025, 9, 30)}

    assert stub_note("FY26", date(2025, 4, 3), date(2025, 9, 1), stub) == "FY26 is the stub"
    assert stub_note("FY26-YTD-SEP", date(2025, 4, 1), date(2025, 9, 30), stub) == (
        "FY26-YTD-SEP is the stub"
    )
    before = (date(2024, 5, 1), date(2025, 6, 1))
    after = (date(2025, 5, 1), date(2025, 11, 1))
    for first, last in (before, after):
        assert stub_note("FY26", first, last, stub) == "reaches into the stub FY26-YTD-SEP"


def test_a_register_keeps_its_booking_dispatch_and_receipt_dates(
    root: Path, tmp_path: Path
) -> None:
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.append(["Bill No", "Bill Date", "Booked", "GRN Date", "Supplier", "GSTIN", "Net", "GST",
                  "Against", "Class"])  # fmt: skip
    sheet.append(["B-1", date(2024, 5, 2), date(2025, 4, 3), date(2024, 5, 4), VENDORS[0],
                  "27ZZZZZ1111Z1Z5", 1000, 180, "INV-1001", "Steel"])  # fmt: skip
    path = tmp_path / "bills.xlsx"
    book.save(path)
    text = """
kind = "registers"
date_format = "%d-%m-%Y"
unit = 1
[purchase.columns]
"Bill No" = "invoice_no"
"Bill Date" = "invoice_date"
"Booked" = "booked_on"
"GRN Date" = "received_on"
"Supplier" = "vendor"
"GSTIN" = "gstin"
"Net" = "amount_inr"
"GST" = "gst_total"
"Against" = "reference"
"Class" = "category"
"""
    run = Run("ingest", {}, root)
    draft = parse_profile("bills", text)
    ingest_source(run, load_config(root), "acme", path, "registers", draft)

    assert rows(
        root,
        "SELECT invoice_date, booked_on, received_on, dispatched_on, gstin, gst_total, reference, "
        "category FROM register_lines",
    ) == [(date(2024, 5, 2), date(2025, 4, 3), date(2024, 5, 4), None, "27ZZZZZ1111Z1Z5", 180,
           "INV-1001", "Steel")]  # fmt: skip

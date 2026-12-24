"""bank_vs_invoices with the register's GST (owner decision 9, 2026-11-30; RE-1, RE-7): a receipt is
matched against the invoice's Amount in Rs plus its GST from the register's tax columns, a line
whose invoice has no GST says it was compared before GST, and customer_collections then shows the
invoices paid in full as received. The answer key's data is that of
tests/unit/test_diligence_bank_match.py; the registers read with the GST profile are synthetic
(tests/register_fixtures.py)."""

from decimal import Decimal as D
from pathlib import Path

from openpyxl import Workbook

from fin.db.conn import connect
from fin.diligence.registers import parse
from fin.extract.registers import read_registers
from fin.paths import company_db_path
from fin.reconcile.format import format_result
from fin.report.dd_tables import recon_table
from tests.register_fixtures import (
    PURCHASE_HEADERS,
    SALES_HEADERS,
    purchase_line,
    sales_line,
    write_registers,
)
from tests.tally_fixtures import CUSTOMERS, VENDORS
from tests.unit.test_diligence_bank_match import BANK, REG, build, go, receipt_and_invoice


def tax(root: Path, number: str, amount_inr: int, **gst: int) -> None:
    """Give an invoice of the answer key a new Amount in Rs and GST columns."""
    columns = ", ".join(f"{k} = ?" for k in gst)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            f"UPDATE register_lines SET amount = ?, amount_inr = ?, {columns} "
            "WHERE file_id = ? AND invoice_no = ?",
            [amount_inr, amount_inr, *gst.values(), REG, number],
        )


def test_gst_in_one_column_counts_as_the_heads_do(tmp_path: Path) -> None:
    root = build(tmp_path / "data")
    tax(root, "INV-1001", 100000, gst_total=20000)

    paid = {x["key"]: x for x in go(root)["lines"]}["INV-1001"]

    assert (paid["kind"], paid["right_amount"], paid["note"]) == ("matched", D(120000), None)


def test_a_receipt_matches_the_invoice_plus_its_gst(tmp_path: Path) -> None:
    root = build(tmp_path / "data")
    tax(root, "INV-1001", 100000, cgst=10000, sgst=10000)
    tax(root, "INV-1007", 300000, igst=54000)

    lines = {x["key"]: x for x in go(root)["lines"]}

    paid = lines["INV-1001"]
    assert (paid["kind"], paid["left_amount"], paid["right_amount"]) == (
        "matched", D(120000), D(120000),
    )  # fmt: skip
    assert paid["note"] is None
    assert lines["INV-1002"]["kind"] == "matched"
    assert lines["INV-1002"]["note"].startswith("compared before GST")
    open_invoice = lines["INV-1007"]
    assert (open_invoice["kind"], open_invoice["right_amount"], open_invoice["amount_inr"]) == (
        "right_only", D(354000), D(-354000),
    )  # fmt: skip
    assert open_invoice["note"] is None
    assert lines["INV-1008"]["note"].startswith("not yet due; compared before GST")
    assert not lines["INV-1008"]["needs_query"]


def test_collections_show_an_invoice_paid_with_its_gst_as_received(tmp_path: Path) -> None:
    root = build(tmp_path / "data")
    tax(root, "INV-1001", 100000, cgst=9000, sgst=9000)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE bank_lines SET credit = 118000 WHERE credit = 120000")
    result = go(root)
    with connect(company_db_path(root, "acme")) as con:
        row = con.execute(
            "SELECT invoiced_inr, received_inr, partly_paid_inr, collection_days "
            "FROM customer_collections WHERE customer = 'CUST-0001'"
        ).fetchone()
    assert row == (D(100000), D(100000), D(0), D("19.0"))
    text = format_result(result)
    assert "lines compared before GST" in text


def test_a_register_with_gst_columns_is_read_with_the_gst_profile(tmp_path: Path) -> None:
    plain = write_registers(tmp_path / "plain.xlsx")
    assert read_registers(plain).profile.name == "billing_registers"

    book = Workbook()
    sales = book.active
    assert sales is not None
    sales.title = "Sales Register"
    sales.append([*SALES_HEADERS, "IGST", "CGST", "SGST", "Cess"])
    sales.append([*sales_line(1, CUSTOMERS[0], 100000), None, 9000, 9000, None])
    sales.append([*sales_line(2, CUSTOMERS[1], 50000), None, None, None, None])
    purchases = book.create_sheet("Purchase Register")
    purchases.append(PURCHASE_HEADERS)
    purchases.append(purchase_line(1, VENDORS[0], 90000))
    path = tmp_path / "gst.xlsx"
    book.save(path)

    table = read_registers(path)
    assert table.profile.name == "billing_registers_gst"
    first, second = parse(table, path.name).lines[:2]
    assert (first.values["cgst"], first.values["sgst"], first.values["igst"]) == (
        D(9000), D(9000), None,
    )  # fmt: skip
    assert second.values["cgst"] is None


def test_an_inr_receipt_of_a_foreign_invoice_is_paid_in_full_with_an_fx_line(
    tmp_path: Path,
) -> None:
    root = build(tmp_path / "data")
    receipt_and_invoice(
        root, (BANK, "INR", "SWIFT INWARD INV-1099", 83000), ("INV-1099", "USD", 1000, 80000)
    )

    lines = [x for x in go(root)["lines"] if "INV-1099" in x["key"]]

    keys = ("kind", "match_pass", "currency", "left_amount", "right_amount", "difference")
    seen = [(*(x[k] for k in keys), x["amount_inr"], x["needs_query"]) for x in lines]
    assert seen == [
        ("matched", "reference", "USD", D(1000), D(1000), D(0), D(0), False),
        ("fx", "reference", "INR", D(83000), D(80000), D(3000), D(3000), False),
    ]
    assert lines[1]["note"].startswith("FX gain: rupees received less the invoices' Amount in Rs")
    with connect(company_db_path(root, "acme")) as con:
        row = con.execute(
            "SELECT invoiced_inr, received_inr, partly_paid_inr FROM customer_collections "
            "WHERE customer = 'CUST-0005' AND period = 'FY25'"
        ).fetchone()
    assert row == (D(240000), D(240000), D(0))


def test_an_inr_receipt_far_from_a_foreign_invoices_rate_stays_a_difference(
    tmp_path: Path,
) -> None:
    root = build(tmp_path / "data")
    receipt_and_invoice(
        root, (BANK, "INR", "SWIFT INWARD INV-1099", 40000), ("INV-1099", "USD", 1000, 80000)
    )

    [line] = [x for x in go(root)["lines"] if "INV-1099" in x["key"]]

    seen = [line[k] for k in ("kind", "currency", "difference", "needs_query")]
    assert seen == ["difference", "INR", D(-40000), False]


def test_a_receipt_18_percent_above_an_invoice_without_gst_is_a_gst_line(tmp_path: Path) -> None:
    root = build(tmp_path / "data")
    receipt_and_invoice(
        root, (BANK, "INR", "NEFT INV-1200", 1180000), ("INV-1200", "INR", 1000000, 1000000)
    )

    result = go(root)
    [line] = [x for x in result["lines"] if x["key"] == "INV-1200"]

    seen = [line[k] for k in ("kind", "left_amount", "right_amount", "difference", "needs_query")]
    assert seen == ["gst", D(1180000), D(1000000), D(180000), False]
    assert line["note"] == (
        "paid as Amount in Rs GST 18% (listed, not queried); the register has no GST for it"
    )
    assert "listed, not queried" in format_result(result)
    with connect(company_db_path(root, "acme")) as con:
        row = con.execute(
            "SELECT received_inr, partly_paid_inr FROM customer_collections "
            "WHERE customer = 'CUST-0005' AND period = 'FY25'"
        ).fetchone()
    assert row == (D(1160000), D(0))


def test_a_difference_no_gst_or_tds_rate_gives_still_needs_a_query(tmp_path: Path) -> None:
    root = build(tmp_path / "data")
    receipt_and_invoice(
        root, (BANK, "INR", "NEFT INV-1200", 1175000), ("INV-1200", "INR", 1000000, 1000000)
    )

    [line] = [x for x in go(root)["lines"] if x["key"] == "INV-1200"]

    assert [line[k] for k in ("kind", "difference", "needs_query")] == [
        "difference", D(175000), True,
    ]  # fmt: skip


def test_a_receipt_of_two_invoices_without_gst_is_one_gst_line_counted_before_gst(
    tmp_path: Path,
) -> None:
    root = build(tmp_path / "data")
    receipt_and_invoice(
        root,
        (BANK, "INR", "NEFT INV-1200 INV-1201", 1770001),
        ("INV-1200", "INR", 1000000, 1000000),
    )
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
            "invoice_date, amount, currency, amount_inr, run_id) VALUES (?, 'Sales', 91, 'sales', "
            "'CUST-0005', 'INV-1201', DATE '2025-03-02', 500000, 'INR', 500000, 'r0')",
            [REG],
        )

    result = go(root)
    [line] = [x for x in result["lines"] if "INV-1201" in x["key"]]

    assert [line[k] for k in ("key", "kind", "difference", "needs_query")] == [
        "INV-1200, INV-1201", "gst", D(270001), False,
    ]  # fmt: skip
    assert "7 lines compared before GST" in format_result(result)


def test_a_foreign_invoice_paid_in_rupees_at_the_rate_band_is_fx_and_past_it_a_difference(
    tmp_path: Path,
) -> None:
    kinds = []
    for credit, where in ((88000, "at"), (88001, "past")):
        root = build(tmp_path / where)
        receipt_and_invoice(
            root, (BANK, "INR", "SWIFT INWARD INV-1099", credit), ("INV-1099", "USD", 1000, 80000)
        )
        kinds.append([x["kind"] for x in go(root)["lines"] if "INV-1099" in x["key"]])

    assert kinds == [["matched", "fx"], ["difference"]]


def test_the_dd_reconciliation_table_has_a_gst_and_tds_column() -> None:
    row = {
        "name": "bank_vs_invoices", "period": "FY25", "matched": 4, "differences": 0,
        "left_only": 0, "right_only": 0, "taxes": 20, "fx": 4, "not_reconciled": 0,
        "unmapped_lines": 0, "in_query": 0, "needs_query": 0, "recon_id": 2,
    }  # fmt: skip

    lines = recon_table({"recon": [row], "stub": None}).splitlines()

    assert "| GST or TDS | FX |" in lines[0]
    assert "| 0 | 0 | 20 | 4 | 0 |" in lines[2]

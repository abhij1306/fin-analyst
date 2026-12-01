"""Second-round reconciliation fixes on the synthetic set of tests/recon_fixtures.py (made-up
names): a rerun lists a query holding a line it changed and the export refuses it (RE-2); a run
whose data changed is not offered for a query (RE-6); a query's amount is without its sign (RE-9);
a payroll file with no employee row is refused (RE-5); a Ledger Vouchers block that does not add
up is a finding (RE-8); totals beside a result carry the difference as a percentage of the larger
side (decision 12b); the bank_vs_tb line names its item (PG-1)."""

import shutil
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from fin.actor import USER
from fin.audit.errors import NothingToExport, PayrollRowInvalid, QueryLinesSuperseded
from fin.audit.logger import Run
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence import ledgers, payroll, queries
from fin.diligence.engagement import require_open
from fin.diligence.export_data import approved_issues
from fin.diligence.sources import ingest_source
from fin.discrepancies.rows import discrepancy_rows, query_text
from fin.map.dictionary import load_seed
from fin.paths import company_db_path, dictionary_db_path
from fin.reconcile import bank, items, run_new
from fin.reconcile.format import format_result, superseded_text
from fin.reconcile.totals import totals, totals_text
from tests.payroll_fixtures import COMPANY, HEADER
from tests.recon_fixtures import ACCOUNTS, write_set, write_vouchers


def run(root: Path) -> Run:
    return Run("test", {}, root)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("template") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, "acme"), "company")
    return root


def load(root: Path, path: Path, kind: str) -> list[str]:
    return ingest_source(run(root), load_config(root), "acme", path, kind, None).lines


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    with connect(company_db_path(data, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    files = write_set(tmp_path)
    for key, kind in (
        ("tb24", "trial_balance"),
        ("tb25", "trial_balance"),
        ("lv", "ledger_vouchers"),
        ("registers", "registers"),
        ("payroll", "payroll"),
    ):
        load(data, files[key], kind)
    proposals = [
        {"ledger": k, "account": v, "confidence": 0.9, "reason": "by name"}
        for k, v in ACCOUNTS.items()
    ]
    ledgers.propose(run(data), "acme", proposals)
    ids = [r["ledger_id"] for r in ledgers.list_ledgers(run(data), "acme")]
    ledgers.confirm(run(data), "acme", ids, actor=USER)
    payroll.confirm_unit(run(data), "acme", "payroll.xlsx", "annual")
    return data


def recon(root: Path, name: str = "sales_register_vs_gl") -> dict[str, Any]:
    [result] = run_new(run(root), "acme", name, "FY25")
    return result


def corrected_registers(tmp_path: Path, amount: int) -> Path:
    """The registers with INV-2003's Amount in Rs changed to `amount` (a corrected file)."""
    path = tmp_path / "registers2.xlsx"
    shutil.copy(tmp_path / "registers.xlsx", path)
    book = load_workbook(path)
    sheet = book["Sales Register"]
    header = [c.value for c in sheet[1]]
    number, rupees = header.index("Invoice No") + 1, header.index("Amount in Rs") + 1
    [row] = [r for r in range(2, sheet.max_row + 1) if sheet.cell(r, number).value == "INV-2003"]
    sheet.cell(row, rupees).value = amount
    book.save(path)
    return path


def raise_and_approve(root: Path) -> tuple[int, dict[str, Any]]:
    result = recon(root)
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    query, _ = items.raise_from_items(run(root), "acme", ids, "Please explain these invoices.")
    queries.set_status(run(root), "acme", [query["query_id"]], "approved")
    return int(query["query_id"]), result


def issues(root: Path) -> list[Any]:
    with connect(company_db_path(root, "acme")) as con:
        return approved_issues(con, "acme", require_open(con, "acme"))


def test_a_rerun_lists_a_query_holding_a_changed_line_and_the_export_refuses_it(
    root: Path, tmp_path: Path
) -> None:
    query_id, first = raise_and_approve(root)
    old = {x["key"]: x["item_id"] for x in first["lines"] if x["needs_query"]}
    assert [i.query_id for i in issues(root)] == [query_id]

    load(root, corrected_registers(tmp_path, 450000), "registers")
    result = recon(root)

    [held] = result["superseded"]
    assert (held["query_id"], held["key"], held["item_id"]) == (
        query_id,
        "INV-2003",
        old["INV-2003"],
    )
    assert held["difference"] == D(400000)
    assert held["now_difference"] == D(450000)
    text = format_result(result)
    assert f"query #{query_id} (approved) holds [item #{old['INV-2003']}] invoice INV-2003" in text
    assert f"now [item #{held['now_item_id']}] left_only" in text
    with pytest.raises(QueryLinesSuperseded, match=f"query #{query_id}: sales_register_vs_gl FY25"):
        issues(root)

    queries.set_status(run(root), "acme", [query_id], "withdrawn", note="figure changed")
    assert recon(root)["superseded"] == []
    with pytest.raises(NothingToExport):
        issues(root)


def test_an_unchanged_line_is_carried_and_not_listed(root: Path) -> None:
    query_id, _ = raise_and_approve(root)
    result = recon(root)
    assert result["superseded"] == []
    assert {x["query_id"] for x in result["lines"] if x["needs_query"]} == {query_id}
    assert [i.query_id for i in issues(root)] == [query_id]


def test_a_run_whose_data_changed_is_not_offered_for_a_query(root: Path, tmp_path: Path) -> None:
    recon(root)
    recon(root, "gl_vs_tb")
    load(root, corrected_registers(tmp_path, 450000), "registers")

    rows = {r["key"]: r for r in discrepancy_rows(root, "acme")["rows"]}

    stale = rows["INV-2003"]
    assert stale["stale"]
    assert not stale["queryable"]
    assert "data changed" in query_text(stale)
    current = rows["Axis Bank Current Account"]
    assert current["queryable"]
    assert not current["stale"]


def test_a_query_amount_is_without_its_sign(root: Path) -> None:
    query = queries.raise_manual(
        run(root), "acme", amount=D(-150000), period="FY25", scope=None,
        sources="tb25.xlsx Trial Balance!B9", question="Why is the balance lower?",
    )  # fmt: skip
    assert query["amount"] == D(150000)


def test_a_payroll_file_with_no_employee_row_is_refused(root: Path, tmp_path: Path) -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Employee Master"
    for line in (COMPANY, "Employee Master as on 31-Mar-2025 (Rs. in Rupees)"):
        sheet.append([line])
    sheet.append(HEADER)
    sheet.append(["Total", None, None, None, None, None, None, None, 0, 0])
    path = tmp_path / "payroll-empty.xlsx"
    book.save(path)
    with pytest.raises(PayrollRowInvalid, match="no employee row"):
        load(root, path, "payroll")


def test_a_ledger_block_that_does_not_add_up_is_a_finding(root: Path, tmp_path: Path) -> None:
    path = write_vouchers(tmp_path / "lv2.xlsx")
    book = load_workbook(path)
    sheet = book.active
    assert sheet is not None
    rows = [r for r in range(1, sheet.max_row + 1) if sheet.cell(r, 1).value == "Ledger: Rent"]
    closing = next(
        r for r in range(rows[0], sheet.max_row + 1) if sheet.cell(r, 2).value == "Closing Balance"
    )
    sheet.cell(closing, 5).value = 120000
    book.save(path)

    lines = load(root, path, "ledger_vouchers")

    with connect(company_db_path(root, "acme")) as con:
        found = con.execute(
            "SELECT label, fin_value, other_value, difference FROM findings "
            "WHERE check_name = 'ledger_block_sum' AND status <> 'superseded'"
        ).fetchall()
    assert found == [("Rent", D(120000), D(100000), D(-20000))]
    assert any("printed closing balance is not their opening plus" in line for line in lines)


def test_totals_give_the_difference_as_a_percentage_of_the_larger_side() -> None:
    line = {"level": "invoice", "currency": None}
    lines = [
        {**line, "kind": "matched", "left_amount": D(900), "right_amount": D(900),
         "difference": D(0)},
        {**line, "kind": "difference", "left_amount": D(100), "right_amount": D(93),
         "difference": D(7)},
        {**line, "kind": "fx", "left_amount": D(5), "right_amount": D(1), "difference": D(4)},
        {**line, "kind": "difference", "currency": "USD", "left_amount": D(10),
         "right_amount": D(1), "difference": D(9)},
        {"level": "month", "kind": "difference", "left_amount": D(1), "right_amount": D(0),
         "difference": D(1)},
    ]  # fmt: skip
    assert totals(lines) == {
        "left": D(1000), "right": D(993), "differences": D(7), "percent": D("0.7"),
        "left_out": 0,
    }  # fmt: skip
    assert totals([]) is None


def test_a_superseded_foreign_currency_line_is_shown_in_its_currency() -> None:
    held = {
        "query_id": 5, "status": "approved", "item_id": 597, "level": "match", "key": "USD-1",
        "kind": "difference", "currency": "USD", "difference": D(-40), "now_item_id": 637,
        "now_kind": "matched", "now_currency": "USD", "now_difference": D(0),
    }  # fmt: skip
    [_, line] = superseded_text({"superseded": [held]})
    assert "then difference difference USD -40; now [item #637] matched difference USD 0" in line
    assert "₹" not in line


def test_a_line_that_compares_nothing_is_left_out_of_the_totals_not_counted_as_zero() -> None:
    line = {"level": "payroll", "currency": None}
    lines = [
        {**line, "kind": "not_reconciled", "left_amount": None, "right_amount": D(5000),
         "difference": None},
    ]  # fmt: skip
    assert totals(lines) == {
        "left": D(0), "right": D(0), "differences": D(0), "percent": None, "left_out": 1,
    }  # fmt: skip
    text = totals_text(lines, ("payroll", "books"))
    assert text is not None
    assert "within" not in text
    assert "1 lines not compared (a figure is missing) are not in these totals" in text


def test_a_result_shows_its_totals_and_bank_vs_tb_names_its_item(root: Path) -> None:
    text = format_result(recon(root))
    assert "totals (rupee lines, amounts without their signs): register" in text
    assert "of the larger side)" in text.splitlines()[1]

    line = {
        "item_id": 7, "kind": "difference", "level": "balance", "key": "cash and bank",
        "left_amount": D(1000), "right_amount": D(990), "difference": D(10), "note": None,
        "query_id": None, "needs_query": False, "currency": None,
    }  # fmt: skip
    result = {"name": bank.TB, "period": "FY25", "recon_id": 3, "threshold": D(100000)}
    text = bank.format_result({**result, "lines": [line]})
    assert "[item #7] bank" in text
    assert "(within 1.0% of the larger side)" in text

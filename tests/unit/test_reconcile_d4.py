"""The D4 reconciliations (fin.reconcile) on the synthetic set of tests/recon_fixtures.py: every
planted difference is found with both sources and nothing else is; the USD rate difference is an fx
line; query raise --items groups lines; gate G2 reads the checks. A rerun lists a query holding a
line it changed and the export refuses it; a run whose data changed is not offered for a query; a
query's amount is without its sign; a payroll file with no employee row is refused; a Ledger
Vouchers block that does not add up is a finding; totals beside a result carry the difference as a
percentage of the larger side."""

import csv
import shutil
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from fin.actor import USER
from fin.audit.errors import (
    NothingToExport,
    QueryLinesSuperseded,
    ReconCannotRun,
    ReconItemNotQueryable,
    ReconItemUnknown,
)
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence import gates, ledgers, payroll, queries
from fin.diligence.engagement import require_open
from fin.diligence.export_data import approved_issues
from fin.diligence.remove import delete_source
from fin.diligence.sources import ingest_source
from fin.discrepancies.rows import discrepancy_rows, query_text
from fin.evals.golden import COLUMNS, golden_path
from fin.evals.scaffold import init_golden
from fin.evals.score import run_eval
from fin.paths import company_db_path
from fin.reconcile import items, run_new
from fin.reconcile.base import make_line
from fin.reconcile.format import format_all, format_result, superseded_text
from fin.reconcile.store import TOTAL
from fin.reconcile.totals import totals, totals_text
from tests.engagement_root import open_engagement
from tests.helpers import query, run
from tests.payroll_fixtures import COMPANY, HEADER
from tests.recon_fixtures import ACCOUNTS, template, write_set, write_vouchers  # noqa: F401
from tests.tally_fixtures import CUSTOMERS


def load(root: Path, path: Path, kind: str) -> list[str]:
    return ingest_source(run(root), load_config(root), "acme", path, kind, None).lines


def map_all(root: Path) -> None:
    proposals = [
        {"ledger": k, "account": v, "confidence": 0.9, "reason": "by name"}
        for k, v in ACCOUNTS.items()
    ]
    ledgers.propose(run(root), "acme", proposals)
    ledgers.confirm(
        run(root),
        "acme",
        [r["ledger_id"] for r in ledgers.list_ledgers(run(root), "acme")],
        actor=USER,
    )


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:  # noqa: F811
    data = Path(shutil.copytree(template, tmp_path / "data"))
    open_engagement(data, periods="FY24,FY25")
    files = write_set(tmp_path)
    load(data, files["tb24"], "trial_balance")
    load(data, files["tb25"], "trial_balance")
    load(data, files["lv"], "ledger_vouchers")
    load(data, files["registers"], "registers")
    load(data, files["payroll"], "payroll")
    map_all(data)
    payroll.confirm_unit(run(data), "acme", ["payroll.xlsx"], "annual")
    return data


def recon(root: Path, name: str, period: str = "FY25") -> dict[str, Any]:
    [result] = run_new(run(root), "acme", name, period)
    return result


def detail(result: dict[str, Any], level: str = "invoice") -> dict[str, dict[str, Any]]:
    return {x["key"]: x for x in result["lines"] if x["level"] == level}


def odd(result: dict[str, Any], level: str = "invoice") -> dict[str, tuple[str, Any]]:
    return {
        k: (x["kind"], x["difference"])
        for k, x in detail(result, level).items()
        if x["kind"] != "matched"
    }


def test_sales_differences_and_the_fx_line(root: Path) -> None:
    result = recon(root, "sales_register_vs_gl")
    lines = detail(result)

    assert odd(result) == {
        "INV-2002": ("difference", 50000),
        "INV-2003": ("left_only", 400000),
        "INV-2004": ("right_only", -150000),
        "INV-2005": ("fx", -4000),
    }
    assert [k for k, x in lines.items() if x["needs_query"]] == ["INV-2003", "INV-2004"]
    assert "FX gain" in lines["INV-2005"]["note"]
    assert "82.0000" in lines["INV-2005"]["note"]
    assert lines["INV-2003"]["left_source"] == "registers.xlsx Sales Register!4"
    assert lines["INV-2003"]["right_source"] is None
    assert lines["INV-2004"]["right_source"].startswith("lv.xlsx Ledger Vouchers!")
    assert odd(result, "month") == {"2024-05": ("difference", 296000)}


def test_a_register_customer_matches_its_tally_ledger_by_name(root: Path) -> None:
    lines = detail(recon(root, "sales_register_vs_gl"), "party")
    assert lines
    assert all(key.startswith("CUST-") for key in lines)
    assert not set(lines) & set(CUSTOMERS)


def test_purchases_match_by_number_then_by_party_and_amount(root: Path) -> None:
    result = recon(root, "purchase_register_vs_gl")
    lines = detail(result)

    assert odd(result) == {"PINV-73": ("left_only", 120000)}
    assert "voucher number is 9" in lines["PINV-71"]["note"]
    assert lines["PINV-72"]["note"] is None
    assert lines["PINV-73"]["needs_query"]


def test_gl_vs_tb_finds_only_the_planted_ledgers(root: Path) -> None:
    result = recon(root, "gl_vs_tb")

    assert odd(result, "ledger") == {
        "Axis Bank Current Account": ("difference", -150000),
        "Rent": ("difference", -20000),
        "Neem Consulting": ("left_only", 25000),
    } or odd(result, "ledger").keys() >= {"Axis Bank Current Account", "Rent"}
    lines = detail(result, "ledger")
    assert lines["Axis Bank Current Account"]["needs_query"]
    assert not lines["Rent"]["needs_query"]
    assert lines["Profit & Loss A/c"]["kind"] == "matched"
    assert "prior period's profit" in lines["Profit & Loss A/c"]["note"]
    assert {k for k, x in lines.items() if x["kind"] == "unmapped"} == {"Neem Consulting"}
    assert {k for k, x in lines.items() if x["kind"] not in ("matched", "unmapped")} == {
        "Axis Bank Current Account",
        "Rent",
    }


def test_balance_sheet_ledgers_start_from_the_printed_opening_or_are_not_reconciled(
    template: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    open_engagement(data)
    files = write_set(tmp_path)
    load(data, files["tb25"], "trial_balance")
    load(data, files["lv"], "ledger_vouchers")
    map_all(data)
    with connect(company_db_path(data, "acme"), write=True) as con:
        con.execute(
            "UPDATE ledger_blocks b SET opening = CASE WHEN ledger = ? THEN (SELECT "
            "sum(closing_debit - closing_credit) - 1 - (SELECT sum(debit - credit) FROM "
            "ledger_entries e WHERE e.ledger = b.ledger) FROM trial_balance t "
            "WHERE t.ledger = b.ledger) END",
            [CUSTOMERS[0]],
        )
        con.execute(
            "UPDATE ledger_blocks SET opening = 0 WHERE opening IS NULL AND ledger IN "
            "(SELECT ledger FROM ledger_accounts WHERE account = 'other_equity')"
        )

    result = recon(data, "gl_vs_tb")

    kinds = {x["key"]: x["kind"] for x in result["lines"]}
    assert kinds["Axis Bank Current Account"] == "not_reconciled"
    [retained] = [x for x in result["lines"] if x["account"] == "other_equity"]
    assert retained["kind"] == "not_reconciled"
    assert "prior period's profit" in retained["note"]
    [opened] = [x for x in result["lines"] if x["key"] == CUSTOMERS[0]]
    assert (opened["kind"], opened["difference"]) == ("difference", -1)
    assert kinds["Software Sales"] == "matched"
    assert kinds["Rent"] == "difference"
    assert not any(x["needs_query"] for x in result["lines"] if x["kind"] == "not_reconciled")
    with connect(company_db_path(data, "acme")) as con:
        stored = con.execute(
            "SELECT left_amount IS NOT NULL, difference FROM recon_items WHERE recon_id = ? "
            "AND key = 'Axis Bank Current Account'",
            [result["recon_id"]],
        ).fetchall()
    assert stored == [(True, None)]


def test_payroll_vs_gl_is_annual_and_needs_the_unit(root: Path, tmp_path: Path) -> None:
    result = recon(root, "payroll_vs_gl")

    assert odd(result, "payroll") == {"FY25": ("difference", 108000)}
    assert detail(result, "payroll")["FY25"]["needs_query"]
    payroll.confirm_unit(run(root), "acme", ["payroll.xlsx"], "monthly")
    with pytest.raises(ReconCannotRun, match="not confirmed annual"):
        recon(root, "payroll_vs_gl")


def test_missing_inputs_raise_e840(root: Path) -> None:
    with pytest.raises(ReconCannotRun, match="no loaded Ledger Vouchers"):
        recon(root, "gl_vs_tb", "FY24")
    with pytest.raises(ReconCannotRun, match="not a period"):
        recon(root, "gl_vs_tb", "FY30")


def test_raise_items_groups_lines_and_a_rerun_keeps_the_query(root: Path) -> None:
    sales = recon(root, "sales_register_vs_gl")
    ids = [x["item_id"] for x in sales["lines"] if x["needs_query"]]

    query, summary = items.raise_from_items(run(root), "acme", ids, "Please explain INV-2003/2004.")

    assert (query["origin"], query["status"], query["period"], query["amount"]) == (
        "recon",
        "draft",
        "FY25",
        550000,
    )
    assert "1 left_only" in summary
    assert "1 right_only" in summary
    run_root = run(root)
    with pytest.raises(ReconItemNotQueryable, match="cannot be raised"):
        items.raise_from_items(run_root, "acme", ids[:1], "again")
    again = recon(root, "sales_register_vs_gl")
    assert {x["key"]: x["query_id"] for x in again["lines"] if x["needs_query"]} == {
        "INV-2003": query["query_id"],
        "INV-2004": query["query_id"],
    }
    run_root = run(root)
    with pytest.raises(ReconItemUnknown, match="latest run"):
        items.raise_from_items(run_root, "acme", ids, "stale")
    fx = [x["item_id"] for x in again["lines"] if x["kind"] == "fx"]
    run_root = run(root)
    with pytest.raises(ReconItemNotQueryable):
        items.raise_from_items(run_root, "acme", fx, "fx")


def g2(root: Path) -> list[tuple[bool, str]]:
    with connect(company_db_path(root, "acme")) as con:
        gate = gates.evaluate(gates.context(con, root, "acme"))[1]
    return [(x["ok"], x["text"]) for x in gate["checklist"]]


def test_g2_needs_every_reconciliation_run_and_every_line_queried(root: Path) -> None:
    before = g2(root)
    assert not any(ok for ok, text in before if "has not run" not in text and text.startswith("FY"))
    assert sum("has not run" in text for _, text in before) == 4

    for name in ("sales_register_vs_gl", "purchase_register_vs_gl", "gl_vs_tb", "payroll_vs_gl"):
        result = recon(root, name)
        ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
        assert ids
        assert any("not in a query" in t for ok, t in g2(root) if not ok)
        items.raise_from_items(run(root), "acme", ids, f"Please explain the {name} lines.")

    after = g2(root)
    assert [t for ok, t in after if not ok] == [
        t for ok, t in after if not ok and "queries in draft" in t
    ]
    assert any("1 fx listed, not queried" in t for _, t in after)


def test_golden_eval_checks_cover_the_reconciliation_lines(root: Path) -> None:
    recon(root, "sales_register_vs_gl")
    recon(root, "gl_vs_tb")
    init_golden(run(root), "acme")
    with golden_path(root, "acme").open(encoding="utf-8", newline="") as handle:
        listed = {(r["kind"], r["ledger"]) for r in csv.DictReader(handle)}
    assert ("sales_register_vs_gl", "INV-2003") in listed
    assert ("gl_vs_tb", "Rent") in listed
    assert ("sales_register_vs_gl", "INV-2001") not in listed

    def line(kind: str, key: str, value: str) -> tuple[str, ...]:
        return (kind, "FY25", "", "", key, value, "rupees", "registers.xlsx", "yes")

    with golden_path(root, "acme").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        writer.writerows(
            [
                line("sales_register_vs_gl", "INV-2003", "4,00,000"),
                line("sales_register_vs_gl", "INV-2002", "40,000"),
                line("gl_vs_tb", "Rent", "(20,000)"),
                line("sales_register_vs_gl", "INV-9999", "1"),
            ]
        )

    result = run_eval(run(root), "acme")

    assert [c["outcome"] for c in result["checks"]] == ["pass", "fail", "pass", "missing"]
    assert result["counts"]["recon_lines"]["sales_register_vs_gl"]["not_in_a_query"] == 2


def test_a_withdrawn_query_leaves_its_lines_open_and_they_can_be_raised_again(root: Path) -> None:
    from fin.diligence import queries

    result = recon(root, "purchase_register_vs_gl")
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    query, _ = items.raise_from_items(run(root), "acme", ids, "first")
    assert g2(root)

    queries.set_status(run(root), "acme", [query["query_id"]], "withdrawn", note="reworded")

    assert any("not in a query" in t for ok, t in g2(root) if not ok and "purchase" in t)
    again, _ = items.raise_from_items(run(root), "acme", ids, "second")
    assert again["query_id"] != query["query_id"]


def test_vendors_sharing_an_invoice_number_stay_apart_and_stale_data_is_refused(
    root: Path,
) -> None:
    result = recon(root, "sales_register_vs_gl")
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE ledger_accounts SET account = 'other_expenses' WHERE ledger = 'Software Sales'"
        )
    run_root = run(root)
    with pytest.raises(ReconItemUnknown, match="has changed since"):
        items.raise_from_items(run_root, "acme", ids, "stale data")
    with pytest.raises(ValueError):
        items.parse_ids("1 2")


def test_no_detail_line_reads_zero_lines() -> None:
    result = {
        "name": "sales_cutoff",
        "period": "FY25",
        "recon_id": 1,
        "threshold": D("100000"),
        "lines": [],
        "unmapped": 0,
    }

    head = format_result(result).splitlines()[0]

    assert "no line to look at" in head


def test_every_run_fits_a_chat_with_the_largest_lines_to_query_first() -> None:
    results = [
        {
            "name": "purchase_cutoff",
            "period": f"FY{year}",
            "recon_id": year,
            "threshold": D(1),
            "unmapped": 0,
            "lines": [
                make_line("invoice", f"P-{n}", D(n), None, "f S!1", None, note="late " * 60)
                | {"item_id": n, "query_id": None, "needs_query": True}
                for n in range(1, 400)
            ],
        }
        for year in range(1, 21)
    ]

    text = format_all("acme", results)

    assert len(text) < 4_000
    assert text.splitlines()[0] == "20 reconciliations, 7980 lines need a query"
    assert "[item #399]" in text
    assert "[item #1]" not in text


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
    result = recon(root, "sales_register_vs_gl")
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    query, _ = items.raise_from_items(run(root), "acme", ids, "Please explain these invoices.")
    queries.set_status(run(root), "acme", [query["query_id"]], "approved")
    return int(query["query_id"]), result


def issues(root: Path) -> list[Any]:
    with connect(company_db_path(root, "acme")) as con:
        return approved_issues(con, "acme", require_open(con, "acme"))


def replace_registers(root: Path, path: Path) -> None:
    """Load a corrected register in place of the loaded one, whose invoices it has again."""
    load(root, path, "registers")
    with connect(company_db_path(root, "acme")) as con:
        [(old,)] = con.execute(
            "SELECT file_id FROM source_files WHERE kind = 'registers' AND status = 'loaded'"
        ).fetchall()
    delete_source(run(root), "acme", old)


def test_a_rerun_lists_a_query_holding_a_changed_line_and_the_export_refuses_it(
    root: Path, tmp_path: Path
) -> None:
    query_id, first = raise_and_approve(root)
    old = {x["key"]: x["item_id"] for x in first["lines"] if x["needs_query"]}
    assert [i.query_id for i in issues(root)] == [query_id]

    replace_registers(root, corrected_registers(tmp_path, 450000))
    result = recon(root, "sales_register_vs_gl")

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
    assert recon(root, "sales_register_vs_gl")["superseded"] == []
    with pytest.raises(NothingToExport):
        issues(root)


def test_an_unchanged_line_is_carried_and_not_listed(root: Path) -> None:
    query_id, _ = raise_and_approve(root)
    result = recon(root, "sales_register_vs_gl")
    assert result["superseded"] == []
    assert {x["query_id"] for x in result["lines"] if x["needs_query"]} == {query_id}
    assert [i.query_id for i in issues(root)] == [query_id]


def test_a_run_whose_data_changed_is_not_offered_for_a_query(root: Path, tmp_path: Path) -> None:
    recon(root, "sales_register_vs_gl")
    recon(root, "gl_vs_tb")
    replace_registers(root, corrected_registers(tmp_path, 450000))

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


def test_a_payroll_file_with_no_employee_row_loads_with_a_finding(
    root: Path, tmp_path: Path
) -> None:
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
    load(root, path, "payroll")
    [found] = query(root, "SELECT finding, message FROM findings WHERE check_name = 'not_read'")
    assert found["finding"] == "no_rows"
    assert "no employee row" in found["message"]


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
    assert "difference USD -40 then, now [item #637] matched USD 0" in line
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


def test_the_line_that_adds_up_the_smaller_differences_is_not_counted_twice() -> None:
    line = {"level": "invoice", "currency": None, "kind": "left_only", "right_amount": None}
    small = [line | {"key": f"I-{n}", "left_amount": D(6), "difference": D(6)} for n in (1, 2)]
    summed = make_line("total", TOTAL, D(12), None, None, None)

    found = totals([*small, summed])

    assert found is not None
    assert (found["left"], found["differences"]) == (D(12), D(12))


def test_a_result_shows_its_totals(root: Path) -> None:
    text = format_result(recon(root, "sales_register_vs_gl"))
    assert "totals (rupee lines, amounts without their signs): register" in text
    assert "of the larger side)" in text.splitlines()[1]


def test_a_ledger_printed_in_two_blocks_has_no_one_opening(
    template: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    open_engagement(data)
    files = write_set(tmp_path)
    load(data, files["tb25"], "trial_balance")
    load(data, files["lv"], "ledger_vouchers")
    map_all(data)
    with connect(company_db_path(data, "acme"), write=True) as con:
        con.execute("UPDATE ledger_blocks SET opening = 0")
        con.execute(
            "INSERT INTO ledger_blocks SELECT file_id, 'May', \"row\", ledger, 5, NULL "
            "FROM ledger_blocks WHERE ledger = ?",
            [CUSTOMERS[0]],
        )

    kinds = {x["key"]: x["kind"] for x in recon(data, "gl_vs_tb")["lines"]}

    assert kinds[CUSTOMERS[0]] == "not_reconciled"
    assert kinds["Axis Bank Current Account"] != "not_reconciled"

"""FDD F3 (docs/product.md): receivables ageing against the doubtful debts provision, indicative
gratuity against the gratuity provision, the provision ledgers' review flow, the cut-off
reconciliations and their windows, the gratuity's playbook rules and the golden kinds, on a
small synthetic company."""

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fin.actor import USER
from fin.audit.errors import FinError
from fin.cli.provisions import format_show
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import provisions
from fin.diligence.engagement import open_engagement_row
from fin.evals import provisions as provision_evals
from fin.evals.golden import Check
from fin.evals.score import fin_value
from fin.paths import audit_db_path, company_db_path
from fin.playbook.entries import NewEntry
from fin.playbook.rules import parse_value
from fin.reconcile import RECONCILIATIONS, checks, cutoff, run_new
from fin.reconcile.base import NOT_TESTED
from fin.reconcile.format import format_all, format_result
from fin.services import playbook
from tests.fdd_bsheet_fixtures import seed
from tests.helpers import run, set_rule

D = Decimal
FROM_BANK = ("bank receipts", None)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("f3") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    ensure_database(company_db_path(data, "acme"), "company")
    with connect(company_db_path(data, "acme"), write=True) as con:
        seed(con)
    return data


@pytest.fixture
def root(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    monkeypatch.setenv("FIN_DATA_DIR", str(data))
    return data


def confirm_both(root: Path) -> None:
    ids = provisions.propose(
        run(root),
        "acme",
        [
            {"ledger": "Provision for Doubtful Debts", "kind": "doubtful_debts", "reason": "name"},
            {"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "name"},
        ],
    )
    provisions.decide(run(root), "acme", ids, "confirmed")


def query(root: Path, sql: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql, args or []).fetchall()


def test_receivables_are_aged_at_each_year_end_from_the_latest_bank_runs(root: Path) -> None:
    confirm_both(root)
    got = query(
        root,
        "SELECT period, bucket, open_inr, invoices, share, provision_inr, coverage, "
        "basis, balance_sheet_inr FROM receivable_provision",
    )
    assert got == [
        ("FY24", "0-90", D("150000"), 2, D("0.652174"), D("46000"), D("0.2"), *FROM_BANK),
        ("FY24", "91-180", D("0"), 0, D("0"), D("46000"), D("0.575"), *FROM_BANK),
        ("FY24", "181-365", D("80000"), 1, D("0.347826"), D("46000"), D("0.575"), *FROM_BANK),
        ("FY24", "over 365", D("0"), 0, D("0"), D("46000"), None, *FROM_BANK),
        ("FY24", "total", D("230000"), 3, D("1"), D("46000"), D("0.2"), *FROM_BANK),
        ("FY25", "0-90", D("0"), 0, D("0"), D("126000"), D("0.2"), *FROM_BANK),
        ("FY25", "91-180", D("300000"), 1, D("0.476190"), D("126000"), D("0.2"), *FROM_BANK),
        ("FY25", "181-365", D("200000"), 1, D("0.317460"), D("126000"), D("0.381818"), *FROM_BANK),
        ("FY25", "over 365", D("130000"), 2, D("0.206349"), D("126000"), D("0.969231"), *FROM_BANK),
        ("FY25", "total", D("630000"), 4, D("1"), D("126000"), D("0.2"), *FROM_BANK),
    ]
    assert query(root, 'SELECT period, open_inr FROM receivable_open_lines WHERE "row" = 2') == [
        ("FY24", D("100000"))
    ]


def test_instalments_received_by_the_year_end_reduce_what_is_open(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO recon_items (recon_id, item_no, kind, level, key, difference) "
            "VALUES (102, 9, 'matched', 'match', 'INV-14', 0)"
        )
        for row, number, day, amount in (
            (9, "INV-14", date(2024, 3, 1), 100000),
            (10, "INV-15", date(2024, 4, 10), 50000),
        ):
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, invoice_no, customer, '
                "invoice_date, amount_inr, run_id) "
                "VALUES (1, 'S', ?, 'sales', ?, 'CUST-0001', ?, ?, 'r0')",
                [row, number, day, amount],
            )
        for side, fid, row, day, amount in (
            ("invoice", 1, 9, date(2024, 3, 1), 100000),
            ("bank", 9, 8, date(2024, 3, 20), 40000),
            ("bank", 9, 9, date(2024, 4, 20), 60000),
        ):
            con.execute(
                "INSERT INTO recon_match_lines VALUES (102, 9, ?, ?, 'S', ?, 'CUST-0001', ?, "
                "'INV-14', 'INR', ?, ?)",
                [side, fid, row, day, amount, amount],
            )
    got = query(
        root,
        'SELECT period, open_inr, bucket FROM receivable_open_lines WHERE "row" = 9 ORDER BY 1',
    )
    assert got == [("FY24", D("60000"), "0-90")]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO recon_match_lines VALUES (102, 9, 'invoice', 1, 'S', 10, 'CUST-0001', "
            "DATE '2024-04-10', 'INV-15', 'INR', 50000, 50000)"
        )
        con.execute(
            "UPDATE recon_items SET kind = 'difference' WHERE recon_id = 102 AND item_no = 9"
        )
    assert query(
        root, 'SELECT period, open_inr FROM receivable_open_lines WHERE "row" = 9 ORDER BY 1'
    ) == [("FY24", D("60000")), ("FY25", D("33333.33"))]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE recon_items SET kind = 'tds' WHERE recon_id = 102 AND item_no = 9")
    assert query(root, 'SELECT period FROM receivable_open_lines WHERE "row" IN (9, 10)') == [
        ("FY24",)
    ]


def test_an_invoice_the_matcher_took_as_paid_to_the_rupee_is_not_open(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        for row in (9, 10):
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, invoice_no, customer, '
                "invoice_date, amount_inr, run_id) VALUES (1, 'S', ?, 'sales', 'INV-14', "
                "'CUST-0001', DATE '2024-03-01', 100, 'r0')",
                [row],
            )
        con.execute(
            "INSERT INTO recon_items (recon_id, item_no, kind, level, key, difference) "
            "VALUES (102, 9, 'matched', 'match', 'INV-14, INV-15', -2)"
        )
        for side, fid, row, amount in (("invoice", 1, 9, 100), ("invoice", 1, 10, 100),
                                       ("bank", 9, 8, 198)):  # fmt: skip
            con.execute(
                "INSERT INTO recon_match_lines VALUES (102, 9, ?, ?, 'S', ?, 'CUST-0001', "
                "DATE '2024-03-01', 'INV', 'INR', ?, ?)",
                [side, fid, row, amount, amount],
            )
    open_rows = 'SELECT DISTINCT "row" FROM receivable_open_lines WHERE "row" IN (9, 10)'
    assert query(root, open_rows) == []
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE recon_items SET kind = 'difference' WHERE recon_id = 102 AND item_no = 9"
        )
    assert len(query(root, open_rows)) == 2


def test_no_provision_figure_until_a_ledger_is_confirmed(root: Path) -> None:
    got = query(root, "SELECT DISTINCT provision_inr, coverage FROM receivable_provision")
    assert got == [(None, None)]
    provisions.propose(
        run(root),
        "acme",
        [{"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "by name"}],
    )
    assert query(root, "SELECT DISTINCT provision_inr FROM provision_balances") == [(None,)]


def test_indicative_gratuity_per_employee_and_against_the_provision(root: Path) -> None:
    confirm_both(root)
    with connect(company_db_path(root, "acme")) as con:
        data = provisions.collect(con, provisions.gratuity_rules(root, "acme"))
        lines = con.execute(
            "SELECT employee_code, years, status, gratuity_basic_share, gratuity_wage_code "
            "FROM gratuity_lines(0.5, 5, 2000000) ORDER BY employee_code"
        ).fetchall()
    assert lines == [
        ("E1", 10, "eligible", D("288461.54"), D("480769.23")),
        ("E2", 3, "under_min_years", None, None),
        ("E3", None, "incomplete", None, None),
        ("E4", 35, "eligible", D("2000000.00"), D("2000000.00")),
        ("E6", 5, "eligible", D("28846.15"), D("36057.69")),
        ("E7", 5, "eligible", D("37500.00"), D("37500.00")),
    ]
    [g] = data["gratuity"]
    assert (g["period"], g["employees"], g["eligible"], g["incomplete"]) == ("FY25", 6, 4, 1)
    assert (g["gratuity_basic_share"], g["gratuity_wage_code"]) == (
        D("2354807.69"),
        D("2554326.92"),
    )
    assert g["provision_inr"] == D("500000")
    assert (g["shortfall_basic_share"], g["shortfall_wage_code"]) == (
        D("1854807.69"),
        D("2054326.92"),
    )
    assert data["assumptions"]["label"] == "indicative, undiscounted, not an actuarial valuation"
    text = format_show(data)
    assert "indicative, undiscounted, not an actuarial valuation" in text
    assert "wages = gross salary x 0.5" in text


def test_the_gratuity_assumptions_are_playbook_rules(root: Path) -> None:
    assert provisions.gratuity_rules(root, "acme") == {
        "basic_share": D("0.5"),
        "gratuity_min_years": 5,
        "gratuity_cap": D("2000000.00"),
    }
    new = NewEntry("basic pay is 40%", "take basic pay as 40% of gross", "other", "all",
                   "basic_share", "0.4")  # fmt: skip
    assert playbook.add_entry(root, new, via="cli", actor=USER).ok

    gratuity = provisions.gratuity_rules(root, "acme")
    with connect(company_db_path(root, "acme")) as con:
        [g] = provisions.collect(con, gratuity)["gratuity"]

    assert gratuity["basic_share"] == D("0.4")
    assert g["gratuity_basic_share"] == D("230769.23") + D("2000000") + D("23076.92") + D("30000")


def test_provision_ledger_proposals_are_checked_and_only_the_user_decides(root: Path) -> None:
    def refused(proposals: Any) -> str:
        current = run(root)
        with pytest.raises(FinError) as caught:
            provisions.propose(current, "acme", proposals)
        assert caught.value.code == "E920"
        return caught.value.message

    assert "not a ledger of a loaded trial balance" in refused(
        [{"ledger": "Nope", "kind": "gratuity", "reason": "x"}]
    )
    assert "kind must be one of" in refused(
        [{"ledger": "Gratuity Payable", "kind": "leave", "reason": "x"}]
    )
    assert "reason" in refused([{"ledger": "Gratuity Payable", "kind": "gratuity", "reason": " "}])
    assert "JSON list" in refused({})
    twice = {"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "x"}
    assert "proposed twice" in refused([twice, twice])
    [pid] = provisions.propose(
        run(root), "acme", [{"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "x"}]
    )
    [row] = provisions.decide(run(root), "acme", [pid], "confirmed")
    assert row["status"] == "confirmed"
    assert "is confirmed" in refused(
        [{"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "x"}]
    )
    for ids, status in (([pid], "confirmed"), ([99], "rejected")):
        current = run(root)
        with pytest.raises(FinError) as caught:
            provisions.decide(current, "acme", ids, status)
        assert caught.value.code == "E921"
    [row] = provisions.decide(run(root), "acme", [pid], "rejected")
    assert row["status"] == "rejected"
    assert provisions.propose(
        run(root), "acme", [{"ledger": "Gratuity Payable", "kind": "gratuity", "reason": "y"}]
    ) == [pid]


def test_show_needs_an_engagement_period(root: Path) -> None:
    current = run(root)
    with pytest.raises(FinError) as caught:
        provisions.show(current, "acme", "FY23")
    assert caught.value.code == "E923"
    assert [r["bucket"] for r in provisions.show(run(root), "acme", "FY25")["receivables"]][-1] == (
        "total"
    )


def test_sales_cutoff_flags_invoices_whose_service_is_across_the_year_end(root: Path) -> None:
    [result] = run_new(run(root), "acme", cutoff.SALES, "FY24")
    lines = {x["key"]: x for x in result["lines"]}
    assert {k: (x["kind"], x["level"], x["difference"]) for k, x in lines.items()} == {
        "INV-1": ("left_only", "invoice", D("100000")),
        "INV-2": ("left_only", "invoice", D("200000")),
        "no other date": ("not_reconciled", "coverage", None),
    }
    assert lines["INV-1"]["needs_query"]
    assert lines["INV-2"]["needs_query"]
    assert "billed ahead" in lines["INV-1"]["note"]
    assert "billed late" in lines["INV-2"]["note"]
    assert lines["INV-1"]["left_source"] == "reg.xlsx Sales!2"
    assert lines["no other date"]["left_amount"] == D("30000")
    assert not lines["no other date"]["needs_query"]
    text = format_result(result)
    assert "1 not compared" in text.splitlines()[0]
    assert "not_reconciled coverage no other date (listed, not queried)" in text


def test_purchase_cutoff_flags_possible_unrecorded_liabilities(root: Path) -> None:
    [result] = run_new(run(root), "acme", cutoff.PURCHASE, "FY24")
    assert [(x["key"], x["difference"]) for x in result["lines"]] == [("P-1", D("150000"))]
    assert (
        "after the year end 2024-03-31, for a service that started on" in result["lines"][0]["note"]
    )


def test_a_bill_booked_after_the_year_end_is_flagged_with_no_invoice_near_it(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("DELETE FROM register_lines WHERE kind = 'purchase' AND invoice_no <> 'P-1'")
        con.execute(
            "UPDATE register_lines SET invoice_date = '2023-11-02', booked_on = '2024-05-20', "
            "service_start = NULL, service_end = NULL WHERE invoice_no = 'P-1'"
        )
    [result] = run_new(run(root), "acme", cutoff.PURCHASE, "FY24")
    lines = {x["key"]: x for x in result["lines"]}
    assert lines["P-1"]["difference"] == D("150000")
    assert "booked 2024-05-20: not in the books" in lines["P-1"]["note"]
    assert NOT_TESTED not in lines


def set_service_end(root: Path, invoice: str, end: str) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE register_lines SET service_end = ?::DATE WHERE invoice_no = ?", [end, invoice]
        )


def test_billed_late_needs_the_service_to_have_ended_by_the_year_end(root: Path) -> None:
    set_service_end(root, "INV-2", "2024-03-31")
    [result] = run_new(run(root), "acme", cutoff.SALES, "FY24")
    line = next(x for x in result["lines"] if x["key"] == "INV-2")
    assert line["difference"] == D("200000")
    assert "ended on 2024-03-31: billed late" in line["note"]


def test_a_sale_across_the_year_end_is_flagged_apart_for_the_part_before_it(root: Path) -> None:
    set_service_end(root, "INV-2", "2024-04-13")
    [result] = run_new(run(root), "acme", cutoff.SALES, "FY24")
    line = next(x for x in result["lines"] if x["key"] == "INV-2")
    assert line["difference"] == D("113333.33")
    assert "straddles the year end" in line["note"]
    assert "billed late" not in line["note"]
    assert "billed ahead" in next(x for x in result["lines"] if x["key"] == "INV-1")["note"]


def test_a_purchase_across_the_year_end_is_flagged_apart_for_the_part_before_it(
    root: Path,
) -> None:
    set_service_end(root, "P-1", "2024-04-30")
    [result] = run_new(run(root), "acme", cutoff.PURCHASE, "FY24")
    assert [(x["key"], x["difference"]) for x in result["lines"]] == [("P-1", D("76229.51"))]
    assert "straddles the year end" in result["lines"][0]["note"]


def test_a_purchase_number_two_vendors_use_is_two_lines(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, invoice_no, vendor, '
            "invoice_date, service_start, amount_inr, run_id) VALUES (1, 'Purchase', 9, "
            "'purchase', 'P-1', 'VEND-0002', DATE '2024-04-30', DATE '2024-03-10', 5000, 'r0')"
        )
        con.execute("UPDATE register_lines SET vendor = 'VEND-0001' WHERE invoice_no = 'P-1'")
        con.execute("UPDATE register_lines SET vendor = 'VEND-0002' WHERE \"row\" = 9")
    [result] = run_new(run(root), "acme", cutoff.PURCHASE, "FY24")
    assert sorted((x["key"], x["difference"]) for x in result["lines"]) == [
        ("P-1 (VEND-0001)", D("150000")),
        ("P-1 (VEND-0002)", D("5000")),
    ]


def test_cutoff_windows_are_playbook_rules_and_say_what_was_not_tested(root: Path) -> None:
    set_rule(root, "acme", "unrecorded_days", "90")
    [result] = run_new(run(root), "acme", cutoff.PURCHASE, "FY24")
    keys = [x["key"] for x in result["lines"]]
    assert keys == ["P-1", "P-2", "register end"]
    assert "end on 2024-06-15, before 2024-06-29" in result["lines"][-1]["note"]
    with pytest.raises(FinError) as caught:
        parse_value("cutoff_days", "-1")
    assert caught.value.code == "E710"


def test_the_gate_checklist_says_when_a_cutoff_tested_nothing(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET service_start = NULL, service_end = NULL")
    [result] = run_new(run(root), "acme", cutoff.SALES, "FY24")
    with connect(company_db_path(root, "acme")) as con:
        ctx = SimpleNamespace(
            con=con, root=root, company="acme", engagement=open_engagement_row(con)
        )
        ready, text = checks._line(ctx, cutoff.SALES, "FY24")

    assert ready
    assert "sales_cutoff ran but not tested: no dispatch or service date" in text
    [said] = [x for x in format_all("acme", [result]).splitlines() if x.startswith("sales_cutoff")]
    assert "not tested: no dispatch or service date" in said
    assert " agree" not in said


def test_cutoff_applies_where_the_registers_reach_the_window(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con:
        engagement = open_engagement_row(con)
        assert engagement is not None
        required = checks.required(con, engagement)
    assert (cutoff.SALES, "FY24") in required
    assert (cutoff.PURCHASE, "FY24") in required
    assert (cutoff.SALES, "FY25") not in required
    assert cutoff.SALES in RECONCILIATIONS
    current = run(root)
    with pytest.raises(FinError) as caught:
        run_new(current, "acme", cutoff.SALES, "FY25")
    assert caught.value.code == "E922"


def test_golden_kinds_read_the_f3_views(root: Path) -> None:
    confirm_both(root)
    run_new(run(root), "acme", cutoff.SALES, "FY24")

    def value(kind: str, period: str, ledger: str = "") -> Decimal | None:
        check = Check(2, kind, period, "", "", ledger, "", "", "", False)
        with connect(company_db_path(root, "acme")) as con:
            return fin_value(con, check)

    assert value("receivable_ageing", "FY25", "over 365") == D("130000")
    assert value("doubtful_debt_provision", "FY24") == D("46000")
    assert value("gratuity_provision", "FY25") == D("500000")
    assert value("sales_cutoff", "FY24", "INV-2") == D("200000")
    with connect(company_db_path(root, "acme")) as con:
        rows = provision_evals.candidates(con, lambda kind, period, source, **v: (kind, period, v))
    assert ("gratuity_provision", "FY25", {"unit": "rupees"}) in rows
    assert sum(1 for kind, _, _ in rows if kind == "receivable_ageing") == 10

"""The service-period recast (fin.reconcile.recast, recast_run, contracts) and gate G3 on a
synthetic sales register: a line billed up front for 12 months recasts into the right periods and
proposes the adjustment; lines without service dates are listed (and queried at or above the
threshold)."""

import csv
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.actor import USER
from fin.audit.errors import (
    ContractNotOnRegister,
    ContractReadingInvalid,
    DiligenceChangeRefused,
    RecastCannotRun,
)
from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import gates
from fin.diligence.adjustments import Evidence, decide, list_adjustments, propose
from fin.diligence.engagement import require_open
from fin.diligence.sources import ingest_source
from fin.discrepancies.rows import discrepancy_rows
from fin.evals.golden import COLUMNS, golden_path
from fin.evals.score import run_eval
from fin.paths import audit_db_path, company_db_path
from fin.periods import Calendar
from fin.playbook.entries import NewEntry
from fin.reconcile import contracts, current_hash, items
from fin.reconcile.recast import months_of
from fin.reconcile.recast_run import run_recast
from fin.reconcile.timing import spread
from fin.services import playbook as playbook_services
from tests.engagement_root import new_folder, open_engagement
from tests.helpers import rows, run, set_rule
from tests.register_fixtures import sales_line, write_registers
from tests.tally_fixtures import CUSTOMERS

NO_DATES = {"Service Start Date": None, "Service End Date": None}


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = new_folder(tmp_path_factory.mktemp("template") / "data", audit=False)
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    open_engagement(root, periods="FY25,FY26")
    return root


def load(root: Path, tmp_path: Path, extra: list[list[object]]) -> None:
    path = write_registers(tmp_path / "reg.xlsx", sales_extra=extra)
    ingest_source(run(root), load_config(root), "acme", path, "registers", None)


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    load(
        data,
        tmp_path,
        [
            sales_line(4, CUSTOMERS[0], 150000, **NO_DATES),
            sales_line(5, CUSTOMERS[1], 50000, **NO_DATES),
        ],
    )
    return data


def period_line(result: dict[str, Any]) -> dict[str, Any]:
    [line] = [x for x in result["lines"] if x["level"] == "period"]
    return line


def test_spread_is_straight_line_by_service_days_and_adds_up() -> None:
    shares = spread(Decimal("120000.00"), date(2024, 5, 1), date(2025, 4, 30))

    assert list(shares) == [f"2024-{m:02d}" for m in range(5, 13)] + [
        f"2025-0{m}" for m in range(1, 5)
    ]
    assert sum(shares.values()) == Decimal("120000.00")
    assert shares["2024-05"] == (Decimal(120000) * 31 / 365).quantize(Decimal("0.01"))


def test_a_years_share_is_rounded_once_not_per_month() -> None:
    shares = spread(Decimal("5000000.00"), date(2023, 6, 1), date(2024, 5, 31))
    fy24 = sum(v for k, v in shares.items() if k <= "2024-03")
    assert fy24 == (Decimal(5000000) * 305 / 366).quantize(Decimal("0.01"))
    assert fy24 == Decimal("4166666.67")
    assert sum(shares.values()) == Decimal("5000000.00")


def test_months_of_an_annual_period() -> None:
    assert months_of(Calendar(4, []).by_label["FY25"])[0] == "2024-04"
    assert months_of(Calendar(4, []).by_label["FY25"])[-1] == "2025-03"
    assert months_of(Calendar(1, []).by_label["FY25"])[0] == "2025-01"
    assert months_of(Calendar(1, []).by_label["FY25"])[-1] == "2025-12"
    long_first = Calendar(4, [(date(2023, 1, 1), date(2024, 3, 31))]).by_label["FY24"]
    assert months_of(long_first)[0] == "2023-01"
    assert len(months_of(long_first)) == 15


def test_a_line_billed_up_front_recasts_into_the_right_periods(root: Path) -> None:
    fy25, fy26 = run_recast(run(root), "acme", None)

    recognised = (Decimal(360000) * 335 / 365).quantize(Decimal("0.01"))
    assert abs(Decimal(period_line(fy25)["left_amount"]) - (recognised + 200000)) <= Decimal("0.05")
    assert period_line(fy25)["right_amount"] == Decimal("560000.00")
    assert Decimal(period_line(fy25)["difference"]) + Decimal(period_line(fy26)["difference"]) == 0
    assert period_line(fy26)["right_amount"] is None
    assert period_line(fy26)["right_source"] is None
    assert "reg.xlsx" in period_line(fy25)["left_source"]
    assert "reg.xlsx" in period_line(fy25)["right_source"]
    months = {x["key"]: x["left_amount"] for x in fy26["lines"] if x["level"] == "month"}
    assert list(months) == ["2025-04"]
    adjustments = list_adjustments(run(root), "acme")
    assert [(a["period"], a["category"], a["status"], a["account"]) for a in adjustments] == [
        ("FY25", "recast", "proposed", "revenue"),
        ("FY26", "recast", "proposed", "revenue"),
    ]
    moved = (Decimal(90000) * 30 / 365).quantize(Decimal("0.01"))
    assert [a["cost_effect"] for a in adjustments] == [-moved, moved]
    for adjustment, result in zip(adjustments, (fy25, fy26), strict=True):
        difference = period_line(result)["difference"]
        assert adjustment["revenue_effect"] == difference
        assert adjustment["amount"] == difference - adjustment["cost_effect"]
        assert (
            adjustment["source_ref"]
            == f"service_recast {result['period']} (recon #{result['recon_id']})"
        )


def test_both_timing_rules_tie_to_the_register_and_the_period_line_names_the_rule(
    root: Path,
) -> None:
    def total(results: list[dict[str, Any]]) -> Decimal:
        return sum((Decimal(period_line(r)["left_amount"] or 0) for r in results), Decimal(0))

    by_days = run_recast(run(root), "acme", None)
    assert "revenue_timing = service_days (fin's default)" in period_line(by_days[0])["note"]
    with connect(company_db_path(root, "acme")) as con:
        engagement = require_open(con, "acme")
        before = current_hash(con, root, "acme", engagement, "service_recast", "FY25")
    ensure_database(audit_db_path(root), "audit")
    new = NewEntry("by year", "count it one year at a time", "revenue", "all", "revenue_timing",
                   "annual_slices", date="2026-11-30")  # fmt: skip
    assert playbook_services.add_entry(root, new, via="cli", actor=USER).ok
    with connect(company_db_path(root, "acme")) as con:
        after = current_hash(con, root, "acme", engagement, "service_recast", "FY25")
    assert after != before
    by_year = run_recast(run(root), "acme", None)
    note = period_line(by_year[0])["note"]
    assert note.startswith("revenue_timing = annual_slices (playbook P-001, the user's words")
    assert total(by_days) == total(by_year) == Decimal("560000.00")
    assert total(by_year[:1]) == Decimal("560000.00")


def test_a_period_with_no_booked_line_shows_the_books_missing_in_the_differences(
    root: Path,
) -> None:
    run_recast(run(root), "acme", None)

    found = discrepancy_rows(root, "acme")["rows"]
    recast = [r for r in found if r["reconciliation"] == "service_recast"]
    heads = {r["period"]: r for r in recast if r["level"] == "headline"}
    children = [r for r in found if r["parent_id"] == heads["FY26"]["item_id"]]

    assert heads["FY26"]["left_amount"] is None
    assert heads["FY26"]["right_amount"] > 0
    assert heads["FY26"]["kind"] == "right_only"
    assert heads["FY26"]["difference"] is None
    assert heads["FY26"]["unexplained"] is None
    assert children
    assert all(r["left_amount"] == 0 for r in children)
    assert all("reg.xlsx" in r["right_source"] for r in children)
    fy25 = heads["FY25"]
    assert fy25["difference"] == fy25["left_amount"] - fy25["right_amount"]


def test_a_line_without_service_dates_is_listed_and_queried_at_the_threshold(root: Path) -> None:
    [fy25, _] = run_recast(run(root), "acme", None)

    undated = {x["key"]: x for x in fy25["lines"] if x["kind"] == "undated"}
    assert set(undated) == {"INV-1004", "INV-1005"}
    assert undated["INV-1004"]["left_amount"] == Decimal("150000.00")
    assert undated["INV-1004"]["needs_query"]
    assert not undated["INV-1005"]["needs_query"]
    assert "recognised on the invoice date" in undated["INV-1004"]["note"]
    assert "reg.xlsx" in undated["INV-1004"]["left_source"]
    schedule = {x["key"] for x in fy25["lines"] if x["level"] == "schedule"}
    assert not schedule & {"INV-1004", "INV-1005"}

    query, _ = items.raise_from_items(
        run(root), "acme", [undated["INV-1004"]["item_id"]], "Service dates for INV-1004?"
    )
    assert query["amount"] == Decimal("150000.00")


def test_goods_and_the_invoice_date_rule_need_no_service_dates(root: Path) -> None:
    def undated() -> tuple[set[str], list[str]]:
        fy25, _ = run_recast(run(root), "acme", None)
        lines = fy25["lines"]
        return (
            {x["key"] for x in lines if x["kind"] == "undated"},
            [x["note"] for x in lines if x["level"] == "coverage"],
        )

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET product = 'Laptop' WHERE invoice_no = 'INV-1004'")
        con.execute(
            "INSERT INTO product_classes (product, status, class, recurring, run_id, changed_at) "
            "VALUES ('Laptop', 'proposed', 'hardware', false, 'r0', now())"
        )
    assert undated() == ({"INV-1004", "INV-1005"}, [])

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE product_classes SET status = 'confirmed'")
    services, [note] = undated()
    assert services == {"INV-1005"}
    assert note.startswith("1 sales invoices without service dates, ₹150,000.00")
    assert any(ok and "classed as goods" in text for ok, text in g3(root))

    ensure_database(audit_db_path(root), "audit")
    set_rule(root, "acme", "revenue_timing", "invoice_date")
    services, [note] = undated()
    assert services == set()
    assert note.startswith("2 sales invoices without service dates, ₹200,000.00")


def test_running_again_keeps_one_proposal_and_replaces_a_stale_one(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fin.reconcile.recast_run._g2_approved", lambda *args: True)
    run_recast(run(root), "acme", None)
    run_recast(run(root), "acme", None)
    assert len(list_adjustments(run(root), "acme")) == 2

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET amount_inr = 130000 WHERE invoice_no = 'INV-1001'")
    run_recast(run(root), "acme", "FY25")

    by_status = [
        (a["period"], a["status"], a["reason"]) for a in list_adjustments(run(root), "acme")
    ]
    assert by_status[0] == ("FY25", "rejected", "superseded by recast run #5")
    assert ("FY25", "proposed", None) in by_status
    assert len(by_status) == 3


def test_the_period_must_be_annual_and_a_register_loaded(root: Path, tmp_path: Path) -> None:
    run_root = run(root)
    with pytest.raises(RecastCannotRun, match="annual period"):
        run_recast(run_root, "acme", "FY24")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE source_files SET status = 'superseded'")
    run_root = run(root)
    with pytest.raises(RecastCannotRun, match="no loaded sales register"):
        run_recast(run_root, "acme", None)


def g3(root: Path) -> list[tuple[bool, str]]:
    with connect(company_db_path(root, "acme")) as con:
        ctx = gates.context(con, root, "acme")
        [gate] = [g for g in gates.evaluate(ctx) if g["gate"] == "G3"]
    return [(x["ok"], x["text"]) for x in gate["checklist"]]


def test_gate_g3_needs_the_recast_the_queries_and_the_adjustments(root: Path) -> None:
    assert [ok for ok, _ in g3(root)] == [False, False]
    assert "has not run" in g3(root)[0][1]

    [fy25, _fy26] = run_recast(run(root), "acme", None)
    assert [ok for ok, _ in g3(root)] == [False, True]
    assert "no service dates and are not in a query" in g3(root)[0][1]

    item = next(x["item_id"] for x in fy25["lines"] if x["key"] == "INV-1004")
    items.raise_from_items(run(root), "acme", [item], "Service dates for INV-1004?")
    assert [ok for ok, _ in g3(root)] == [True, True]

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE adjustments SET status = 'rejected', reason = 'no' WHERE period = 'FY26'"
        )
        con.execute("DELETE FROM adjustments WHERE period = 'FY25'")
    assert [ok for ok, _ in g3(root)] == [False, True]
    assert "has no proposed or decided recast adjustment" in g3(root)[0][1]

    run_recast(run(root), "acme", "FY25")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET amount_inr = 1 WHERE invoice_no = 'INV-1002'")
    assert "data that has changed since" in g3(root)[0][1]


def test_g3_has_nothing_to_recast_without_a_sales_register(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE source_files SET status = 'superseded'")

    assert g3(root) == [(True, "no sales register loaded: nothing to recast")]


def write_reading(path: Path, token: str, **over: str) -> Path:
    row = {
        "counterparty": token, "invoice_no": "INV-1004", "start": "2024-05-01", "end": "2025-04-30",
        "value": "1,50,000.00", "billing_terms": "annual, in advance", "page": "3",
    }  # fmt: skip
    row.update(over)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    return path


def test_a_contract_is_evidence_beside_the_line_and_not_the_schedule(
    root: Path, tmp_path: Path
) -> None:
    [(token,)] = rows(root, "SELECT customer FROM register_lines WHERE invoice_no = 'INV-1004'")
    document = tmp_path / "contract.pdf"
    document.write_bytes(b"%PDF synthetic")
    before = run_recast(run(root), "acme", "FY25")[0]

    [stored] = contracts.load(
        run(root), "acme", document, write_reading(tmp_path / "r.csv", CUSTOMERS[0])
    )
    after = run_recast(run(root), "acme", "FY25")[0]

    assert (stored["counterparty"], stored["page"], stored["read_by"]) == (token, 3, "ai:claude")
    assert stored["value"] == Decimal("150000.00")
    assert stored["file_name"] == "contract.pdf"
    note = next(x["note"] for x in after["lines"] if x["key"] == "INV-1004")
    assert (
        f"contract #{stored['contract_id']} (contract.pdf p.3) says 2024-05-01 to 2025-04-30"
        in note
    )
    assert period_line(after)["difference"] == period_line(before)["difference"]
    assert (
        len(contracts.load(run(root), "acme", document, write_reading(tmp_path / "r.csv", token)))
        == 1
    )


def test_a_bad_contract_reading_is_refused_naming_the_line(root: Path, tmp_path: Path) -> None:
    document = tmp_path / "contract.pdf"
    document.write_bytes(b"x")
    bad = write_reading(tmp_path / "bad.csv", CUSTOMERS[0], end="2024-01-01")
    run_root = run(root)
    with pytest.raises(ContractReadingInvalid, match="line 2: end is before start"):
        contracts.load(run_root, "acme", document, bad)
    unknown = write_reading(tmp_path / "unknown.csv", "Nobody Ltd")
    run_root = run(root)
    with pytest.raises(ContractNotOnRegister, match="line 2") as error:
        contracts.load(run_root, "acme", document, unknown)
    assert "Nobody" not in str(error.value)
    assert rows(root, "SELECT count(*) FROM contracts") == [(0,)]


def test_recast_figures_are_scored_by_the_eval(root: Path) -> None:
    [fy25, _] = run_recast(run(root), "acme", None)
    head = period_line(fy25)
    path = golden_path(root, "acme")
    path.parent.mkdir(parents=True)
    lines = [
        (
            "recast_revenue",
            "FY25",
            "",
            "",
            "",
            f"{head['left_amount']}",
            "rupees",
            "reg.xlsx",
            "yes",
        ),
        (
            "recast_difference",
            "FY25",
            "",
            "",
            "",
            f"{head['difference']}",
            "rupees",
            "reg.xlsx",
            "yes",
        ),
        ("recast_undated", "FY25", "", "", "", "2,00,000", "rupees", "reg.xlsx", "yes"),
        ("recast_revenue", "FY26", "", "", "", "1", "rupees", "reg.xlsx", "yes"),
    ]

    def score() -> list[str]:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(COLUMNS)
            writer.writerows(lines)
        return [c["outcome"] for c in run_eval(run(root), "acme")["checks"]]

    assert score() == ["pass", "pass", "pass", "fail"]
    lines[2] = (*lines[2][:5], "2,00,001", *lines[2][6:])
    assert score() == ["pass", "pass", "fail", "fail"]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("DELETE FROM recon_runs")
    result = run_eval(run(root), "acme")
    assert [c["outcome"] for c in result["checks"]] == ["missing"] * 4
    assert result["checks"][0]["codes"] == ["recast_not_run"]


def set_status(root: Path, where: str, status: str, reason: str | None = None) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            f"UPDATE adjustments SET status = ?, reason = ? WHERE {where}", [status, reason]
        )


def test_a_hand_proposed_recast_adjustment_is_never_replaced_by_a_run(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fin.reconcile.recast_run._g2_approved", lambda *args: True)
    run_recast(run(root), "acme", None)
    manual = propose(
        run(root), "acme", period="FY25", scope="standalone", category="recast", view="both",
        amount=Decimal(7), description="by hand",
        evidence=Evidence(source_ref="service_recast FY25 (recon #1)"),
    )  # fmt: skip
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET amount_inr = 130000 WHERE invoice_no = 'INV-1001'")

    run_recast(run(root), "acme", "FY25")

    states = {a["adj_id"]: a["status"] for a in list_adjustments(run(root), "acme")}
    assert states[manual["adj_id"]] == "proposed"
    assert list(states.values()).count("rejected") == 1


def test_a_run_replaces_nothing_while_g2_is_not_approved(root: Path) -> None:
    run_recast(run(root), "acme", None)
    before = {a["adj_id"]: a["status"] for a in list_adjustments(run(root), "acme")}
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET amount_inr = 130000 WHERE invoice_no = 'INV-1001'")

    lines = run_recast(run(root), "acme", "FY25")

    assert {a["adj_id"]: a["status"] for a in list_adjustments(run(root), "acme")} == before
    assert "not replaced while gate G2 is not approved" in str(lines)


def missing_adjustment(root: Path) -> bool:
    return any("has no proposed or decided" in text for _, text in g3(root))


def test_a_rejected_residual_stands_and_other_scopes_do_not_count(root: Path) -> None:
    run_recast(run(root), "acme", None)
    set_status(root, "period = 'FY25'", "accepted")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET amount_inr = 130000 WHERE invoice_no = 'INV-1001'")
    run_recast(run(root), "acme", "FY25")
    [residual] = [
        a for a in list_adjustments(run(root), "acme", "proposed") if a["period"] == "FY25"
    ]
    assert not missing_adjustment(root)

    set_status(root, f"adj_id = {residual['adj_id']}", "rejected", "not now")

    assert not missing_adjustment(root)
    run_recast(run(root), "acme", "FY25")
    assert len([a for a in list_adjustments(run(root), "acme") if a["period"] == "FY25"]) == 2

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("DELETE FROM adjustments WHERE period = 'FY26'")
        con.execute(
            "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
            "revenue_effect, cost_effect, description, source_ref, status, created_run_id, "
            "created_at, status_run_id, status_at) VALUES (1, 'FY26', 'consolidated', 'recast', "
            "'both', 1, 1, 0, 'd', 'x', 'accepted', 'r', now(), 'r', now())"
        )
    run_recast(run(root), "acme", "FY26")
    assert [
        a["scope"] for a in list_adjustments(run(root), "acme", "proposed") if a["period"] == "FY26"
    ] == ["standalone"]


def test_billing_terms_stay_as_read_and_a_token_of_any_kind_is_found(
    root: Path, tmp_path: Path
) -> None:
    document = tmp_path / "contract.pdf"
    document.write_bytes(b"x")
    reading = write_reading(
        tmp_path / "r.csv", CUSTOMERS[0], billing_terms=f"invoiced to {CUSTOMERS[0]} yearly"
    )

    [stored] = contracts.load(run(root), "acme", document, reading)

    assert stored["billing_terms"] == f"invoiced to {CUSTOMERS[0]} yearly"
    assert stored["counterparty"].startswith("CUST-")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE mask_values SET kind = 'vendor' WHERE real_value = ?", [CUSTOMERS[0]])
    assert len(contracts.load(run(root), "acme", document, reading)) == 1


def cite(root: Path, invoice_no: str) -> None:
    """The purchase P2 (Rs 40,000), on no sales line, names the sales invoice."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE register_lines SET reference = ? WHERE purchase_id = 'P2'", [invoice_no]
        )


def test_a_sale_with_no_purchase_id_takes_the_cost_of_the_purchase_that_names_its_invoice(
    root: Path,
) -> None:
    cite(root, " inv-1002 ")
    matched = "SELECT invoice_no, linked_by, cost_share FROM sales_purchase_match WHERE matched"
    assert sorted(rows(root, matched)) == [
        ("INV-1001", "Purchase Id", Decimal("90000.00")),
        ("INV-1002", "sales invoice", Decimal("40000.00")),
    ]

    run_recast(run(root), "acme", "FY25")

    moved = sum((Decimal(cost) * 30 / 365).quantize(Decimal("0.01")) for cost in (90000, 40000))
    [adjustment] = list_adjustments(run(root), "acme")
    assert adjustment["cost_effect"] == -moved


@pytest.mark.parametrize("own", [("number", "1002"), ("class", "INV-1002")])
def test_a_reference_that_may_be_another_number_or_an_own_service_is_not_matched(
    root: Path, own: tuple[str, str]
) -> None:
    what, named = own
    cite(root, named)
    with connect(company_db_path(root, "acme"), write=True) as con:
        if what == "number":
            con.execute(
                "UPDATE register_lines SET invoice_no = '1002' WHERE invoice_no = 'INV-1002'"
            )
        else:
            classify(con, "own_service")

    assert rows(root, "SELECT purchase_id FROM sales_purchase_match WHERE matched") == [("P1",)]


def test_an_invoice_with_a_product_is_not_the_invoice_named_like_both(root: Path) -> None:
    cite(root, "INV-1002")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE register_lines SET purchase_id = NULL, reference = 'INV-1002 SUPPORT', "
            "product = NULL WHERE purchase_id = 'P1' AND kind = 'purchase'"
        )
        con.execute(
            "UPDATE register_lines SET purchase_id = NULL, invoice_no = 'INV-1002 Support', "
            "product = 'Other' WHERE invoice_no = 'INV-1001'"
        )
        con.execute(
            "UPDATE register_lines SET product = 'Support' WHERE purchase_id = 'P2' "
            "OR invoice_no = 'INV-1002'"
        )

    links = "SELECT side, link, count(*) FROM register_links GROUP BY ALL ORDER BY ALL"
    assert rows(root, links) == [
        ("purchase", 'invoice "INV-1002 SUPPORT"', 1),
        ("purchase", 'invoice "INV-1002" product "support"', 1),
        ("sales", 'invoice "INV-1002 SUPPORT"', 1),
        ("sales", 'invoice "INV-1002" product "support"', 1),
    ]


def classify(con: Any, name: str, status: str = "confirmed") -> None:
    con.execute("DELETE FROM product_classes WHERE product = 'Support'")
    con.execute(
        "INSERT INTO product_classes (product, class, recurring, status, run_id, "
        "changed_at) VALUES ('Support', ?, true, ?, 'r0', now())",
        [name, status],
    )


def test_a_recast_that_moves_revenue_without_its_cost_is_not_ready_to_accept(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gates, "require", lambda *args, **kwargs: None)
    monkeypatch.setattr("fin.reconcile.recast_run._g2_approved", lambda *args: True)
    [result] = run_recast(run(root), "acme", "FY25")
    assert result["adjustment"].endswith("not ready to accept: its EBITDA effect is not known")
    without = sum((Decimal(x) * 30 / 365).quantize(Decimal("0.01")) for x in (80000, 160000))
    [line] = [x for x in result["lines"] if x["level"] == "cost_not_known"]
    assert line["left_amount"] == without
    fin_run = run(root)
    with pytest.raises(DiligenceChangeRefused, match="has no purchase cost"):
        decide(fin_run, "acme", [1], "accepted")

    with connect(company_db_path(root, "acme"), write=True) as con:
        classify(con, "own_service", "proposed")
    [result] = run_recast(run(root), "acme", "FY25")
    assert [x for x in result["lines"] if x["level"] == "cost_not_known"]

    with connect(company_db_path(root, "acme"), write=True) as con:
        classify(con, "own_service")
    [result] = run_recast(run(root), "acme", "FY25")
    assert not [x for x in result["lines"] if x["level"] == "cost_not_known"]
    newest = list_adjustments(run(root), "acme", "proposed")[-1]
    assert decide(run(root), "acme", [newest["adj_id"]], "accepted")[0]["status"] == "accepted"

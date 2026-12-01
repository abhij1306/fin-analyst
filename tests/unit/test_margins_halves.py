"""SPEC-22 row 4: purchase-to-sale matching, the named margins, revenue by fiscal half and the stub
against the same months a year before, on register lines written straight into a company database.
Answer key worked by hand (engagement FY24, FY25 and the stub FY26-YTD-SEP, threshold 100000):

FY25 core sales: S1 Gateway 600000 and S2 Install kit 300000 share purchase P1 (two purchase lines,
400000 + 300000 = 700000): 700000 x 600000 / 900000 = 466666.67 and 233333.33. S3 Gateway 250000
on P2 (200000). S4 Gateway 180000 with no Purchase Id; S7 Gateway 120000 on P9, which no purchase
line has. S5 Support (own service) 500000, S6 Widget (no class) 50000. Core 2000000, matched
1150000 (coverage 0.575), cost 900000, margin 250000 (0.217391 of matched sales).
Pass-through customer PT: Licence 100000 on P4 (95000), not in the core match.

Halves under service_days: FY24-H1 300000; FY24-H2 200000 + 120000 of F3 (240000 over 1 Oct 2023
to 30 Sep 2024: 183 of 366 days in each half); FY25-H1 1880000 + 120000 = 2000000; FY25-H2 120000.
Under annual_slices F3's one contract year is recognised in full in Oct 2023: FY24-H2 440000,
FY25-H1 1880000. Stub: 400000 in May 2025 against 2000000 in Apr to Sep 2024.
"""

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin import margins
from fin.audit.logger import Run
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import analytics, halves
from fin.diligence.analysis_tables import BY_NAME
from fin.paths import audit_db_path, company_db_path
from fin.playbook.resolve import DEFAULT
from fin.reconcile import NOT_GATED, items, run_new
from fin.reconcile.sales_purchases import NAME
from fin.reconcile.timing import ANNUAL_SLICES, SERVICE_DAYS, Timing

D = Decimal
FILES = [
    (1, "FY24", "2023-04-01", "2024-03-31", "audited"),
    (2, "FY25", "2024-04-01", "2025-03-31", "audited"),
    (3, "FY26-YTD-SEP", "2025-04-01", "2025-09-30", "unaudited"),
]
Sale = tuple[int, str, str, str | None, str, int, str | None, date | None, date | None]
SALES: list[Sale] = [
    (1, "A", "Gateway", "FY24", "2023-05-10", 300000, None, None, None),
    (1, "A", "Gateway", "FY24", "2023-11-10", 200000, None, None, None),
    (1, "C", "Support", "FY24", "2023-10-01", 240000, None, date(2023, 10, 1), date(2024, 9, 30)),
    (2, "A", "Gateway", "FY25", "2024-05-10", 600000, "P1", None, None),
    (2, "A", "Install kit", "FY25", "2024-05-10", 300000, "P1", None, None),
    (2, "B", "Gateway", "FY25", "2024-08-01", 250000, "P2", None, None),
    (2, "B", "Gateway", "FY25", "2024-09-01", 180000, None, None, None),
    (2, "C", "Support", "FY25", "2024-06-01", 500000, None, None, None),
    (2, "D", "Widget", "FY25", "2024-07-01", 50000, None, None, None),
    (2, "B", "Gateway", "FY25", "2024-10-01", 120000, "P9", None, None),
    (2, "PT", "Licence", "FY25", "2024-04-15", 100000, "P4", None, None),
    (3, "A", "Gateway", "FY26-YTD-SEP", "2025-05-10", 400000, None, None, None),
]
PURCHASES = [("P1", 400000), ("P1", 300000), ("P2", 200000), ("P4", 95000), ("P3", 50000)]
CLASSES = [("Gateway", "hardware"), ("Install kit", "resale"), ("Support", "own_service"),
           ("Licence", "resale")]  # fmt: skip


def run(root: Path) -> Run:
    return Run("test", {}, root)


def _sale(con: Any, row: int, line: Sale) -> None:
    file_id, customer, product, period, billed, amount, pid, start, end = line
    con.execute(
        'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
        "invoice_date, product, amount_inr, period, purchase_id, service_start, service_end, "
        "run_id) VALUES (?, 'Sales', ?, 'sales', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'r0')",
        [file_id, row, customer, f"INV-{row}", billed, product, amount, period, pid, start, end],
    )


def _files(con: Any) -> None:
    for file_id, period, start, end, basis in FILES:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (?, 1, 'registers', ?, 'x', 'x', ?, ?, ?, ?, 'registers', "
            "'loaded', 'r0', ?)",
            [file_id, f"reg{file_id}.xlsx", period, start, end, basis, utcnow()],
        )


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("margins") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    path = company_db_path(data, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, status, "
            "opened_run_id, opened_at) VALUES ('FY24,FY25', 100000, 'FY26-YTD-SEP', '2025-04-01', "
            "'2025-09-30', 'open', 'r0', ?)",
            [utcnow()],
        )
        _files(con)
        for row, line in enumerate(SALES, start=1):
            _sale(con, row, line)
        for row, (pid, amount) in enumerate(PURCHASES, start=1):
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, vendor, invoice_no, '
                "invoice_date, amount_inr, period, purchase_id, run_id) VALUES (2, 'Purchase', ?, "
                "'purchase', 'VEN-0001', ?, '2024-05-01', ?, 'FY25', ?, 'r0')",
                [row, f"PO-{row}", amount, pid],
            )
        for product, klass in CLASSES:
            con.execute(
                "INSERT INTO product_classes (product, status, class, confidence, reason, run_id, "
                "changed_at) VALUES (?, 'confirmed', ?, 0.9, 'test', 'r0', ?)",
                [product, klass, utcnow()],
            )
        con.execute(
            "INSERT INTO passthrough_customers VALUES (1, 'PT', 'test', 'r0', ?)", [utcnow()]
        )
    return data


@pytest.fixture
def root(base: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(base, tmp_path / "data"))


def query(root: Path, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        return fetch_dicts(con, sql, params or [])


def write(root: Path, sql: str, params: list[Any] | None = None) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(sql, params or [])


def test_a_purchase_shared_by_two_lines_is_counted_once_and_adds_up(root: Path) -> None:
    rows = query(
        root,
        'SELECT "row", product, cost_share, share_of_purchase, sharing_lines, purchase_cost '
        "FROM sales_purchase_match WHERE purchase_id = 'P1' ORDER BY \"row\"",
    )
    assert [(r["product"], r["cost_share"], r["sharing_lines"]) for r in rows] == [
        ("Gateway", D("466666.67"), 2),
        ("Install kit", D("233333.33"), 2),
    ]
    assert rows[0]["purchase_cost"] == D("700000.00")
    assert rows[0]["share_of_purchase"] == D("0.666667")


def test_margin_by_segment_and_product_line(root: Path) -> None:
    rows = query(
        root,
        "SELECT level, product_line, revenue, matched_revenue, matched_cost, transaction_margin, "
        "transaction_margin_share, coverage FROM margin_by WHERE period = 'FY25' "
        "AND segment = 'core'",
    )
    by = {r["product_line"]: r for r in rows}
    assert by[None]["level"] == "segment"
    assert (by[None]["revenue"], by[None]["matched_revenue"], by[None]["matched_cost"]) == (
        D("2000000.00"), D("1150000.00"), D("900000.00"),
    )  # fmt: skip
    assert by[None]["transaction_margin"] == D("250000.00")
    assert by[None]["transaction_margin_share"] == D("0.217391")
    assert by[None]["coverage"] == D("0.575000")
    assert by["Gateway"]["matched_cost"] == D("666666.67")
    assert by["Install kit"]["transaction_margin"] == D("66666.67")
    assert by["Widget"]["matched_cost"] is None
    assert by["Widget"]["transaction_margin"] is None


def test_a_superseded_register_is_not_read(root: Path) -> None:
    write(
        root,
        "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
        "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES "
        "(9, 1, 'registers', 'old.xlsx', 'y', 'y', 'FY25', '2024-04-01', '2025-03-31', 'audited', "
        "'registers', 'superseded', 'r0', ?)",
        [utcnow()],
    )
    with connect(company_db_path(root, "acme"), write=True) as con:
        _sale(con, 99, (9, "A", "Gateway", "FY25", "2024-05-10", 600000, "P1", None, None))
    row = query(
        root,
        "SELECT matched_cost, revenue FROM margin_by WHERE period = 'FY25' AND segment = 'core' "
        "AND level = 'segment'",
    )[0]
    assert (row["revenue"], row["matched_cost"]) == (D("2000000.00"), D("900000.00"))


def _recon(root: Path, period: str = "FY25") -> list[dict[str, Any]]:
    result = run_new(run(root), "acme", NAME, period)[0]
    return result["lines"]


def test_reconciliation_lines_coverage_classes_and_unmatched_resale(root: Path) -> None:
    lines = _recon(root)
    coverage = {x["key"]: x for x in lines if x["level"] == "coverage"}
    assert coverage["matched sales"]["left_amount"] == D("2000000.00")
    assert coverage["matched sales"]["right_amount"] == D("1150000.00")
    assert "coverage 57.50%" in coverage["matched sales"]["note"]
    assert "transaction margin ₹" in coverage["matched sales"]["note"]
    assert coverage["no purchase: own_service"]["left_amount"] == D("500000.00")
    assert coverage["no purchase: hardware"]["left_amount"] == D("300000.00")
    assert coverage["no purchase: unmapped"]["left_amount"] == D("50000.00")
    assert "fin map products" in coverage["no purchase: unmapped"]["note"]
    matched = [x for x in lines if x["level"] == "match"]
    assert [(x["left_amount"], x["right_amount"], x["needs_query"]) for x in matched] == [
        (D("600000.00"), D("466666.67"), False),
        (D("300000.00"), D("233333.33"), False),
        (D("250000.00"), D("200000.00"), False),
    ]
    assert "66.67% of the purchase" in matched[0]["note"]
    invoices = {x["key"]: x for x in lines if x["level"] == "invoice"}
    assert set(invoices) == {"INV-7", "INV-10"}
    assert invoices["INV-7"]["kind"] == "left_only"
    assert invoices["INV-7"]["needs_query"]
    assert "no Purchase Id" in invoices["INV-7"]["note"]
    assert "P9 is on no purchase register line" in invoices["INV-10"]["note"]


def test_an_unmatched_resale_line_can_be_raised_as_a_query(root: Path) -> None:
    lines = _recon(root)
    item = next(x["item_id"] for x in lines if x["key"] == "INV-7")
    query_row, summary = items.raise_from_items(run(root), "acme", [item], "Purchase for INV-7?")
    assert query_row["amount"] == D("180000.00")
    assert summary == "1 left_only ₹180,000.00"


def test_the_reconciliation_is_not_a_gate_input() -> None:
    assert NAME in NOT_GATED


def test_bridge_names_each_margin_and_leaves_missing_inputs_empty(root: Path) -> None:
    rows = {r["name"]: r for r in query(root, "SELECT * FROM margin_bridge WHERE period = 'FY25'")}
    assert list(rows) == list(margins.NAMES)
    tx = rows["transaction_margin"]
    assert (tx["revenue"], tx["cost"], tx["margin"]) == (
        D("1150000.00"), D("900000.00"), D("250000.00"),
    )  # fmt: skip
    for name in ("ledger_material_margin", "gross_margin", "reported_ebitda"):
        assert rows[name]["margin"] is None
        assert rows[name]["note"]
        assert rows[name]["class"] == "open"
    assert "gross margin" not in margins.NAMES["ledger_material_margin"].lower()


def _ledgers_and_statements(root: Path) -> None:
    write(
        root,
        "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
        "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES "
        "(5, 1, 'trial_balance', 'tb.xlsx', 'z', 'z', 'FY25', '2024-04-01', '2025-03-31', "
        "'audited', 'tally_tb', 'loaded', 'r0', ?)",
        [utcnow()],
    )
    for row, (ledger, account, debit, credit) in enumerate(
        [("Sales", "revenue", 0, 1900000), ("Hardware purchases", "purchases_stock_in_trade",
          950000, 0)], start=1,
    ):  # fmt: skip
        write(
            root,
            'INSERT INTO trial_balance (file_id, sheet, "row", period, row_type, ledger, '
            "closing_debit, closing_credit, run_id) VALUES (5, 'TB', ?, 'FY25', 'ledger', ?, ?, "
            "?, 'r0')",
            [row, ledger, debit, credit],
        )
        write(
            root,
            "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) VALUES "
            "(?, 'confirmed', ?, 'r0', ?)",
            [ledger, account, utcnow()],
        )
    for account, value in [("revenue", 2000000), ("cost_of_materials", 800000), ("pbt", 300000),
                           ("finance_cost", 50000), ("depreciation", 100000),
                           ("other_income", 20000)]:  # fmt: skip
        write(
            root,
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) VALUES (?, 'FY25', 'FY25', "
            "12, '2025-03-31', 'standalone', ?, 'test', 'user', 'stated', 'r0', ?)",
            [account, value, utcnow()],
        )


def test_each_bridge_step_with_its_source(root: Path) -> None:
    _ledgers_and_statements(root)
    write(
        root,
        "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
        "archive_path, run_id, ingested_at, basis) VALUES ('fs.pdf', 'd', 1, 'FY25', "
        "'standalone', 'loaded', 'x', 'r0', now(), 'audited')",
    )
    rows = {r["name"]: r for r in query(root, "SELECT * FROM margin_bridge WHERE period = 'FY25'")}
    ledger = rows["ledger_material_margin"]
    assert (ledger["revenue"], ledger["cost"], ledger["margin"], ledger["margin_share"]) == (
        D("1900000.00"), D("950000.00"), D("950000.00"), D("0.500000"),
    )  # fmt: skip
    assert ledger["class"] == "confirmed"
    gross = rows["gross_margin"]
    assert (gross["margin"], gross["margin_share"], gross["class"]) == (
        D("1200000.00"), D("0.600000"), "management",
    )  # fmt: skip
    ebitda = rows["reported_ebitda"]
    assert (ebitda["margin"], ebitda["margin_share"]) == (D("430000.00"), D("0.215000"))
    assert rows["transaction_margin"]["margin_share"] == D("0.217391")


def test_a_trading_company_with_no_cost_of_materials_has_a_gross_margin(root: Path) -> None:
    for account, value in [("revenue", 2000000), ("purchases_stock_in_trade", 1500000)]:
        write(
            root,
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) VALUES (?, 'FY25', 'FY25', "
            "12, '2025-03-31', 'standalone', ?, 'test', 'user', 'stated', 'r0', ?)",
            [account, value, utcnow()],
        )
    gross = next(
        r
        for r in query(root, "SELECT * FROM margin_bridge WHERE period = 'FY25'")
        if r["name"] == "gross_margin"
    )
    assert (gross["cost"], gross["margin"], gross["note"]) == (
        D("1500000.00"), D("500000.00"), None,
    )  # fmt: skip


def _halves(root: Path, timing: str) -> dict[str, list[dict[str, Any]]]:
    """The registry's half-year tables under `timing`, with the months `fin.diligence.analyses`
    passes."""
    with connect(company_db_path(root, "acme")) as con:
        months = {"months": halves.recognised_months(con, Timing(timing, DEFAULT))}
        return {
            name: fetch_dicts(con, BY_NAME[name].select(False), months)
            for name in ("halves", "stub_vs_prior")
        }


def _by_half(data: dict[str, Any], segment: str = "core") -> dict[str, Decimal]:
    return {
        r["label"]: r["revenue"]
        for r in data["halves"]
        if r["segment"] == segment and r["class"] == "all"
    }


def test_halves_add_to_the_year_under_service_days(root: Path) -> None:
    data = _halves(root, SERVICE_DAYS)
    assert _by_half(data) == {
        "FY24-H1": D("300000.00"), "FY24-H2": D("320000.00"), "FY25-H1": D("2000000.00"),
        "FY25-H2": D("120000.00"), "FY26-H1": D("400000.00"),
    }  # fmt: skip
    assert _by_half(data, "passthrough") == {"FY25-H1": D("100000.00")}
    rows = {(r["label"], r["segment"], r["class"]): r for r in data["halves"]}
    assert rows[("FY25-H1", "core", "all")]["growth"] == D("5.666667")
    assert rows[("FY25-H2", "core", "all")]["growth"] == D("-0.625000")
    assert rows[("FY26-H1", "core", "all")]["basis"] == "unaudited"
    assert rows[("FY25-H1", "core", "own_service")]["revenue"] == D("620000.00")
    assert rows[("FY24-H1", "core", "all")]["prior_label"] is None


def test_halves_follow_the_annual_slices_rule(root: Path) -> None:
    data = _halves(root, ANNUAL_SLICES)
    found = _by_half(data)
    assert (found["FY24-H2"], found["FY25-H1"]) == (D("440000.00"), D("1880000.00"))


def test_stub_against_the_same_months_a_year_before(root: Path) -> None:
    rows = {r["segment"]: r for r in _halves(root, SERVICE_DAYS)["stub_vs_prior"]}
    core = rows["core"]
    assert (core["stub_revenue"], core["prior_revenue"], core["growth"]) == (
        D("400000.00"), D("2000000.00"), D("-0.800000"),
    )  # fmt: skip
    assert core["comparable"]
    assert core["basis"] == "unaudited"
    assert (core["prior_start"], core["prior_end"]) == (date(2024, 4, 1), date(2024, 9, 30))


def test_a_month_the_prior_register_does_not_cover_is_not_comparable(root: Path) -> None:
    write(root, "UPDATE source_files SET period_start = '2024-06-01' WHERE file_id = 2")
    data = _halves(root, SERVICE_DAYS)
    core = next(r for r in data["stub_vs_prior"] if r["segment"] == "core")
    assert not core["comparable"]
    assert core["months_not_covered"] == "2024-04, 2024-05"
    assert core["prior_revenue"] is None
    assert core["growth"] is None


def test_a_stub_month_no_register_covers_has_no_stub_figure(root: Path) -> None:
    write(root, "UPDATE source_files SET period_end = '2025-06-30' WHERE file_id = 3")
    core = next(r for r in _halves(root, SERVICE_DAYS)["stub_vs_prior"] if r["segment"] == "core")
    assert not core["comparable"]
    assert core["months_not_covered"] == "2025-07, 2025-08, 2025-09"
    assert core["stub_revenue"] is None
    assert core["growth"] is None
    assert core["prior_revenue"] == D("2000000.00")


def test_analytics_names_the_margins_and_the_rule(root: Path) -> None:
    data = analytics.collect(run(root), "acme")
    text = analytics.format_report("acme", data)
    assert "Revenue by half: Basis: sales register recognised by month under the rule" in text
    assert f"Rules: revenue_timing = service_days ({DEFAULT})." in text
    assert "Ledger material margin (revenue ledgers less material and stock ledgers)" in text
    assert "Transaction margin (matched sales less their purchases)" in text
    assert "Stub against the prior year: Basis: the stub (unaudited management accounts" in text
    assert "| FY25-H1 | " in text
    assert "| passthrough | resale | ₹100,000.00 |" in text

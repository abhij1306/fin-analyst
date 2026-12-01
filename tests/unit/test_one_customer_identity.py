"""One customer identity, one revenue split and a true evidence class in every view (audit fixes
DILIG-1, 2, 5, 6, 8, 10, 12 and 14). Answer key worked by hand:

- CUST-0002 is merged into CUST-0001 (core); CUST-0004 into CUST-0003, which is on the
  pass-through list; CUST-0005 is marked not a customer by the user.
- FY25: CUST-0001 500000, CUST-0002 300000, CUST-0003 200000, CUST-0004 100000, CUST-0005 50000,
  so core 800000, pass-through 300000, non-customer 50000.
- FY24: CUST-0001 400000, CUST-0003 150000, CUST-0005 20000.
- Trading statements FY25: revenue 2000000, stock purchases 1200000, inventory change -100000, so
  the gross margin is 900000, 45% of revenue.
"""

import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.actor import USER
from fin.audit.logger import Run
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import analyses, customers, halves, product_classes
from fin.diligence.analysis_tables import BY_NAME
from fin.diligence.engagement import rupees
from fin.paths import audit_db_path, company_db_path
from fin.reconcile.timing import ANNUAL_SLICES, SERVICE_DAYS, Timing

D = Decimal
LINES = [
    ("CUST-0001", "FY25", "2024-05-10", 500000),
    ("CUST-0002", "FY25", "2024-11-10", 300000),
    ("CUST-0003", "FY25", "2024-06-10", 200000),
    ("CUST-0004", "FY25", "2025-01-10", 100000),
    ("CUST-0005", "FY25", "2024-07-10", 50000),
    ("CUST-0001", "FY24", "2023-05-10", 400000),
    ("CUST-0003", "FY24", "2023-06-10", 150000),
    ("CUST-0005", "FY24", "2023-07-10", 20000),
]


def run(root: Path) -> Run:
    return Run("test", {}, root)


def write(root: Path, sql: str, params: list[Any] | None = None) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(sql, params or [])


def query(root: Path, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        return fetch_dicts(con, sql, params or [])


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("identity") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    path = company_db_path(data, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'registers', 'reg.xlsx', 'x', 'x', 'FY25', "
            "'2023-04-01', '2025-03-31', 'audited', 'registers', 'loaded', 'r0', ?)",
            [utcnow()],
        )
        for row, (customer, period, billed, amount) in enumerate(LINES):
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
                "invoice_date, product, amount_inr, period, run_id) VALUES (1, 'Sales', ?, "
                "'sales', ?, ?, ?, 'Service', ?, ?, 'r0')",
                [row, customer, f"INV-{row}", billed, amount, period],
            )
        con.execute(
            "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
            "changed_at) VALUES ('CUST-0002', 'CUST-0001', 'r', 'confirmed', 'r0', ?), "
            "('CUST-0004', 'CUST-0003', 'r', 'confirmed', 'r0', ?)",
            [utcnow(), utcnow()],
        )
        con.execute(
            "INSERT INTO passthrough_customers VALUES (1, 'CUST-0003', 'email', 'r0', ?)",
            [utcnow()],
        )
        customers.sync(con, "r0")
        product_classes.sync(con, "r0")
    people = {r["customer"]: r["customer_id"] for r in query(data, "SELECT * FROM customers")}
    customers.mark_non_customers(run(data), "acme", [people["CUST-0005"]], actor=USER)
    return data


@pytest.fixture
def root(base: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(base, tmp_path / "data"))


def audited(root: Path, *years: str) -> None:
    for year in years:
        write(
            root,
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at, basis) VALUES (?, ?, 1, ?, 'standalone', "
            "'loaded', 'x', 'r0', now(), 'audited')",
            [f"fs{year}.pdf", year, year],
        )


def test_every_view_reads_one_customer_and_one_segment(root: Path) -> None:
    [split] = query(root, "SELECT * FROM revenue_split WHERE period = 'FY25'")
    assert (split["core_revenue"], split["passthrough_revenue"]) == (D(800000), D(300000))
    assert split["non_customer_revenue"] == D(50000)
    by_customer = query(
        root,
        "SELECT segment, sum(revenue) AS revenue FROM customer_revenue WHERE period = 'FY25' "
        "GROUP BY segment ORDER BY segment",
    )
    assert by_customer == [
        {"segment": "core", "revenue": D(800000)},
        {"segment": "non_customer", "revenue": D(50000)},
        {"segment": "passthrough", "revenue": D(300000)},
    ]
    lines = query(root, "SELECT DISTINCT customer FROM passthrough_lines WHERE period = 'FY25'")
    assert lines == [{"customer": "CUST-0003"}]
    [core] = query(
        root,
        "SELECT value FROM books_measures() WHERE measure = 'core_revenue' AND period = 'FY25'",
    )
    assert core["value"] == D(800000)
    ties = query(root, "SELECT period, parts, total FROM databook_checks WHERE check_no = 5")
    assert {r["period"]: r["parts"] - r["total"] for r in ties} == {"FY24": 0, "FY25": 0}
    assert segments(root) == {
        view: {"core": D(800000), "passthrough": D(300000), "non_customer": D(50000)}
        for view in ("split", "customers", "margins")
    }


def segments(root: Path) -> dict[str, dict[str, Decimal]]:
    """FY25 revenue per segment as the revenue split, the customer views and the margins give it."""
    [split] = query(root, "SELECT * FROM revenue_split WHERE period = 'FY25'")
    customers_ = query(
        root,
        "SELECT segment, sum(revenue) AS revenue FROM customer_revenue WHERE period = 'FY25' "
        "GROUP BY segment",
    )
    margins = query(
        root,
        "SELECT segment, revenue FROM margin_by WHERE period = 'FY25' AND level = 'segment'",
    )
    names = ("core", "passthrough", "non_customer")
    return {
        "split": {n: split[f"{n}_revenue"] for n in names},
        "customers": {n: D(0) for n in names} | {r["segment"]: r["revenue"] for r in customers_},
        "margins": {n: D(0) for n in names} | {r["segment"]: r["revenue"] for r in margins},
    }


def test_a_merge_into_a_non_customer_moves_both_tokens_in_every_view(root: Path) -> None:
    people = {r["customer"]: r["customer_id"] for r in query(root, "SELECT * FROM customers")}
    customers.mark_non_customers(run(root), "acme", [people["CUST-0001"]], actor=USER)
    expected = {"core": D(0), "passthrough": D(300000), "non_customer": D(850000)}
    assert segments(root) == {view: expected for view in ("split", "customers", "margins")}
    [core] = query(
        root,
        "SELECT value FROM books_measures() WHERE measure = 'core_revenue' AND period = 'FY25'",
    )
    assert core["value"] == D(0)


def test_a_contract_filed_under_a_merged_name_covers_the_customer(root: Path) -> None:
    write(
        root,
        "INSERT INTO contracts (engagement_id, counterparty, start_date, end_date, file_name, "
        "sha256, page, read_by, run_id, created_at) VALUES (1, 'CUST-0002', '2024-04-01', "
        "'2026-03-31', 'c.pdf', 'c', 1, 'user', 'r0', ?)",
        [utcnow()],
    )
    [row] = query(
        root,
        "SELECT counterparty, contract_on_file FROM contract_coverage "
        "WHERE party_kind = 'customer'",
    )
    assert row == {"counterparty": "CUST-0001", "contract_on_file": True}


def test_the_class_follows_the_audited_documents(root: Path) -> None:
    def classes() -> dict[str, tuple[str, str]]:
        rows = query(root, "SELECT period, basis, class FROM revenue_split WHERE annual")
        return {r["period"]: (r["basis"], r["class"]) for r in rows}

    assert classes() == {"FY24": ("unaudited", "management"), "FY25": ("unaudited", "management")}
    audited(root, "FY25")
    assert classes() == {"FY24": ("unaudited", "management"), "FY25": ("audited", "confirmed")}


def half_tables(root: Path, timing: Timing) -> dict[str, list[dict[str, Any]]]:
    """The registry's half-year tables under `timing`, with the months `fin.diligence.analyses`
    passes."""
    with connect(company_db_path(root, "acme")) as con:
        months = {"months": halves.recognised_months(con, timing)}
        return {
            name: fetch_dicts(con, BY_NAME[name].select(False), months)
            for name in ("halves", "halves_vs_year")
        }


def test_a_proposed_class_is_inference_in_the_halves_and_the_run_rate(root: Path) -> None:
    audited(root, "FY24", "FY25")
    write(
        root, "UPDATE register_lines SET contract_start = '2023-04-01', contract_end = '2026-03-31'"
    )
    proposal = [{"product": "Service", "class": "recurring", "confidence": 0.8, "reason": "fee"}]
    product_classes.propose(run(root), "acme", proposal)
    data = half_tables(root, Timing(ANNUAL_SLICES, "annual"))
    core = [r for r in data["halves"] if r["segment"] == "core" and r["class"] != "all"]
    assert core
    assert {r["evidence"] for r in core} == {"inference"}
    assert {r["class"] for r in query(root, "SELECT class FROM run_rate()")} == {"inference"}


def test_halves_add_up_to_the_year_per_segment(root: Path) -> None:
    data = half_tables(root, Timing(ANNUAL_SLICES, "annual"))
    year = {
        (r["period"], r["segment"]): r["revenue"]
        for r in query(
            root,
            "SELECT period, segment, sum(revenue) AS revenue FROM customer_revenue GROUP BY ALL",
        )
    }
    sums: dict[tuple[str, str], Decimal] = {}
    for r in data["halves"]:
        if r["class"] == "all":
            key = (r["period"], r["segment"])
            sums[key] = sums.get(key, D(0)) + r["revenue"]
    assert sums == year
    assert {r["difference"] for r in data["halves_vs_year"]} == {D(0)}


def test_the_halves_show_their_timing_difference_from_the_year(root: Path) -> None:
    write(
        root,
        "UPDATE register_lines SET service_start = '2024-10-01', service_end = '2025-09-30' "
        "WHERE customer = 'CUST-0001' AND period = 'FY25'",
    )
    data = half_tables(root, Timing(SERVICE_DAYS, "test"))
    ties = data["halves_vs_year"]
    [core] = [r for r in ties if (r["period"], r["segment"]) == ("FY25", "core")]
    assert core["invoiced"] == D(800000)
    assert core["difference"] == core["halves"] - core["invoiced"] < 0
    table = {"name": "halves_vs_year", "title": "Halves", "basis": "b", "rules": [], "rows": ties}
    text = "\n".join(analyses.text_lines([table], rupees))
    assert f"FY25 | core | ₹{core['halves']:,} | ₹800,000.00 | -₹" in text


def test_customer_retention_is_the_customer_basis(root: Path) -> None:
    one = query(root, "SELECT period, net_retention, class FROM customer_retention ORDER BY 1")
    other = query(
        root,
        "SELECT period, net_retention, class FROM retention_by_basis WHERE basis = 'customer' "
        "ORDER BY 1",
    )
    assert one
    assert one == other


def test_a_trading_company_has_one_gross_margin(root: Path) -> None:
    for account, value in [("revenue", 2000000), ("purchases_stock_in_trade", 1200000),
                           ("change_in_inventories", -100000)]:  # fmt: skip
        write(
            root,
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) VALUES (?, 'FY25', 'FY25', "
            "12, '2025-03-31', 'standalone', ?, 'test', 'user', 'stated', 'r0', ?)",
            [account, value, utcnow()],
        )
    [metric] = query(root, "SELECT gross_margin FROM metrics_wide WHERE period = 'FY25'")
    [step] = query(
        root,
        "SELECT margin, margin_share FROM margin_bridge "
        "WHERE name = 'gross_margin' AND period = 'FY25'",
    )
    assert step["margin"] == D(900000)
    assert metric["gross_margin"] == step["margin_share"] == D("0.45")

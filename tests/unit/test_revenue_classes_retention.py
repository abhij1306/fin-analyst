"""SPEC-22 row 3: revenue classes, the non-customer segment, the retention bases, the retention
bridge, the run-rate and the second revenue timing rule, on register lines written straight into a
company database. Answer key worked by hand:

- A (core): FY24 subscription 12 x 50000 and an add-on 200000; FY25 subscription 10 x 48000, the
  add-on dropped: contraction 320000 = dropped 200000 + volume 100000 + price 20000.
- B: FY23 400000, nothing in FY24, FY25 450000: returning in FY25.
- C: FY24 300000, nothing in FY25; billed 20 Jun 2025 (no period): lost, billed late.
- E: a three-year licence 1 Oct 2023 to 30 Sep 2026 billed up front 3600000 in FY24.
- V: a partner incentive 250000 in FY25, marked not a customer by the user.

Each line: customer, product, period, invoice date, amount, quantity, rate, contract start.
"""

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from fin.actor import USER
from fin.audit.errors import CustomerMappingInvalid, ProductClassInvalid
from fin.cli import app
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import analyses, customers, product_classes
from fin.diligence.engagement import rupees
from fin.paths import audit_db_path, company_db_path
from fin.reconcile.timing import ANNUAL_SLICES, SERVICE_DAYS, recognised
from tests.helpers import query, run

D = Decimal
SUB, ADDON, LICENCE, INCENTIVE = "Subscription", "Add-on", "Licence (3 years)", "Partner incentive"
LINES: list[tuple[str, str, str | None, str, int, int | None, int | None, date | None]] = [
    ("A", SUB, "FY24", "2023-05-10", 600000, 12, 50000, None),
    ("A", ADDON, "FY24", "2023-05-10", 200000, None, None, None),
    ("A", SUB, "FY25", "2024-05-10", 480000, 10, 48000, None),
    ("B", SUB, "FY23", "2022-05-10", 400000, None, None, None),
    ("B", SUB, "FY25", "2024-06-10", 450000, None, None, None),
    ("C", SUB, "FY24", "2023-07-10", 300000, None, None, None),
    ("C", SUB, None, "2025-06-20", 75000, None, None, None),
    ("E", LICENCE, "FY24", "2023-10-01", 3600000, None, None, date(2023, 10, 1)),
    ("V", INCENTIVE, "FY25", "2024-09-30", 250000, None, None, None),
]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The database built once per module; each test works on a copy."""
    data = tmp_path_factory.mktemp("revenue") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    path = company_db_path(data, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY23,FY24,FY25', 'open', 'r0', ?)",
            [utcnow()],
        )
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'registers', 'reg.xlsx', 'x', 'x', 'FY25', "
            "'2024-04-01', '2025-03-31', 'audited', 'registers', 'loaded', 'r0', ?)",
            [utcnow()],
        )
        for row, (customer, product, period, billed, amount, qty, rate, start) in enumerate(LINES):
            end = None if start is None else date(2026, 9, 30)
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
                "invoice_date, product, quantity, rate, amount_inr, period, contract_start, "
                "contract_end, run_id) VALUES (1, 'Sales', ?, 'sales', ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, 'r0')",
                [row, customer, f"INV-{row}", billed, product, qty, rate, amount, period, start,
                 end],
            )  # fmt: skip
        customers.sync(con, "r0")
        product_classes.sync(con, "r0")
    return data


def proposal(product: str, chosen: str, recurring: bool) -> dict[str, Any]:
    return {
        "product": product,
        "class": chosen,
        "recurring": recurring,
        "confidence": 0.9,
        "reason": "what the lines say",
    }


def ids(root: Path, table: str, key: str, name: str) -> dict[str, int]:
    with connect(company_db_path(root, "acme")) as con:
        return {r[name]: r[key] for r in fetch_dicts(con, f"SELECT {key}, {name} FROM {table}")}


@pytest.fixture(scope="module")
def classed_base(template: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Subscription, add-on and incentive confirmed; the licence only proposed; V not a customer."""
    root = Path(shutil.copytree(template, tmp_path_factory.mktemp("classed") / "data"))
    proposals = [
        proposal(SUB, "own_service", True),
        proposal(ADDON, "one_time", False),
        proposal(LICENCE, "own_service", True),
        proposal(INCENTIVE, "incentive", False),
    ]
    assert product_classes.propose(run(root), "acme", proposals) == 4
    found = ids(root, "product_classes", "product_class_id", "product")
    picked = [found[SUB], found[ADDON], found[INCENTIVE]]
    product_classes.confirm(run(root), "acme", picked, actor=USER)
    people = ids(root, "customers", "customer_id", "customer")
    customers.mark_non_customers(run(root), "acme", [people["V"]], actor=USER)
    return root


@pytest.fixture
def classed(classed_base: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(classed_base, tmp_path / "data"))


def collect(root: Path) -> list[dict[str, Any]]:
    """The tables `fin analytics` prints, read through the registry."""
    with connect(company_db_path(root, "acme")) as con:
        return analyses.read(con, root, "acme", "analytics")


def test_revenue_by_class_flags_provisional_and_leaves_growth_empty_for_a_new_class(
    classed: Path,
) -> None:
    rows = {
        (r["period"], r["segment"], r["class"], r["recurring"]): r
        for r in query(classed, "SELECT * FROM revenue_by_class")
    }
    fy25 = rows[("FY25", "core", "own_service", True)]
    assert fy25["revenue"] == D("930000.00")
    assert fy25["prior_revenue"] == D("4500000.00")
    assert fy25["growth"] == D("-0.793333")
    assert rows[("FY24", "core", "own_service", True)]["provisional"] is True
    assert rows[("FY24", "core", "own_service", True)]["provisional_revenue"] == D("3600000.00")
    assert fy25["provisional"] is False
    assert ("FY25", "core", "one_time", False) not in rows
    incentive = rows[("FY25", "non_customer", "incentive", False)]
    assert incentive["revenue"] == D("250000.00")
    assert incentive["prior_period"] == "FY24"
    assert incentive["growth"] is None


def test_unclassed_products_are_unmapped(root: Path) -> None:
    classes = {r["class"] for r in query(root, "SELECT * FROM revenue_by_class")}
    assert classes == {"unmapped"}


def ruled(root: Path, rule: str, value: str | None, sql: str) -> list[dict[str, Any]]:
    """`sql` as plain SQL reads it with `rule` holding `value` in rule_values (no playbook sync, so
    the value stays as set)."""
    with connect(company_db_path(root, "acme"), write=True, rules=False) as con:
        con.execute("UPDATE rule_values SET value = ? WHERE rule = ?", [value, rule])
        return fetch_dicts(con, sql)


def test_each_retention_basis(classed: Path) -> None:
    rows = {
        (r["basis"], r["slice"]): r
        for r in ruled(
            classed,
            "size_bands",
            "1000000",
            "SELECT * FROM retention_bases() WHERE period = 'FY25'",
        )
    }
    customer = rows[("customer", "")]
    assert (customer["prior_units"], customer["retained_units"], customer["new_units"]) == (3, 1, 1)
    assert customer["prior_revenue"] == D("4700000.00")
    assert customer["lost_revenue"] == D("3900000.00")
    assert customer["contraction"] == D("320000.00")
    assert customer["net_retention"] == D("0.102128")
    recurring = rows[("recurring", "")]
    assert recurring["prior_revenue"] == D("4500000.00")
    assert recurring["provisional_lines"] == 1
    pairs = rows[("customer_product", "")]
    assert (pairs["prior_units"], pairs["retained_units"]) == (4, 1)
    assert rows[("product_line", SUB)]["logo_retention"] == D("0.500000")
    assert rows[("product_line", ADDON)]["retained_units"] == 0
    assert rows[("size_band", "below 1000000")]["prior_units"] == 2
    assert rows[("size_band", "1000000 and above")]["lost_units"] == 1
    plain = ruled(
        classed, "size_bands", "1000000", "SELECT * FROM retention_by_basis WHERE period = 'FY25'"
    )
    assert {(r["basis"], r["slice"]) for r in plain} == set(rows)
    plain = ruled(classed, "size_bands", None, "SELECT DISTINCT basis FROM retention_by_basis")
    assert "size_band" not in {r["basis"] for r in plain}


def test_a_non_customer_is_left_out_everywhere(classed: Path) -> None:
    units = query(classed, "SELECT DISTINCT unit FROM retention_units")
    assert "V" not in {r["unit"] for r in units}
    revenue = query(classed, "SELECT segment FROM customer_revenue WHERE customer = 'V'")
    assert [r["segment"] for r in revenue] == ["non_customer"]
    cohorts = query(classed, "SELECT * FROM customer_core_years WHERE customer = 'V'")
    assert cohorts == []
    count = query(
        classed,
        "SELECT value FROM books_measures() WHERE measure = 'customer_count' AND period = 'FY25'",
    )
    assert count[0]["value"] == D(2)


def test_bridge_causes_add_up_and_late_billing_settles(classed: Path) -> None:
    def bridge(late: int) -> dict[str, Any]:
        sql = "SELECT * FROM retention_bridge() WHERE basis = 'invoice_year' AND period = 'FY25'"
        return ruled(classed, "late_billing_months", str(late), sql)[0]

    six = bridge(6)
    assert six["contraction_product_dropped"] == D("200000.00")
    assert six["contraction_volume"] == D("100000.00")
    assert six["contraction_price"] == D("20000.00")
    assert six["contraction_unexplained"] == 0
    assert six["contraction_offset_product_added"] == 0
    assert six["contraction"] == D("320000.00")
    assert (six["lost_customers"], six["lost_rebilled"]) == (2, D("300000.00"))
    assert six["rebilled_settled"] is False
    assert (six["returning_customers"], six["returning_revenue"]) == (1, D("450000.00"))
    assert six["new_customers"] == 0
    two = bridge(2)
    assert two["lost_rebilled"] == 0
    assert two["rebilled_settled"] is True


def test_run_rate_counts_contracts_in_force(classed: Path) -> None:
    rows = {r["period"]: r for r in query(classed, "SELECT * FROM run_rate()")}
    assert rows["FY24"]["run_rate"] == D("1200000.00")
    assert rows["FY24"]["provisional_lines"] == 1
    assert rows["FY24"]["settled"] is True
    assert rows["FY25"]["settled"] is False
    assert rows["FY23"]["run_rate"] == 0
    assert rows["FY24"]["lines_left_out"] == 6
    assert rows["FY24"]["left_out_share"] == D("0.390347")


def test_run_rate_is_not_known_when_no_recurring_line_has_contract_dates(classed: Path) -> None:
    licence = ids(classed, "product_classes", "product_class_id", "product")[LICENCE]
    product_classes.reject(run(classed), "acme", [licence], actor=USER)
    rows = query(classed, "SELECT * FROM run_rate()")
    assert all(
        r["run_rate"] is None and "(no service or contract dates): not known" in r["note"]
        for r in rows
    )


def test_a_product_with_an_unpriced_line_is_unexplained_not_volume(classed: Path) -> None:
    with connect(company_db_path(classed, "acme"), write=True) as con:
        con.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
            "invoice_date, product, amount_inr, period, run_id) VALUES (1, 'Sales', 99, 'sales', "
            "'A', 'INV-99', '2024-06-10', ?, 10000, 'FY25', 'r0')",
            [SUB],
        )
    by_year = "SELECT * FROM retention_bridge() WHERE basis = 'invoice_year' AND period = 'FY25'"
    [bridge] = query(classed, by_year)
    assert (bridge["contraction_volume"], bridge["contraction_price"]) == (0, 0)
    assert bridge["contraction_unexplained"] == D("110000.00")
    assert bridge["contraction_product_dropped"] == D("200000.00")


def test_run_rate_is_not_known_without_a_recurring_class(root: Path) -> None:
    rows = query(root, "SELECT * FROM run_rate()")
    assert all(r["run_rate"] is None and "not known" in r["note"] for r in rows)


def test_analytics_names_the_rules_and_their_source(classed: Path) -> None:
    tables = {t["name"]: t for t in collect(classed)}
    bands, late = tables["retention_bases"]["rules"]
    assert bands.startswith("size_bands = ")
    assert late == "late_billing_months = 6 (fin's default)"
    assert tables["retention_bridge"]["rules"] == ["late_billing_months = 6 (fin's default)"]
    text = "\n".join(analyses.text_lines(list(tables.values()), rupees))
    assert "Rules: late_billing_months = 6 (fin's default)." in text
    assert "customer size band" in text


def test_both_timing_rules_on_one_contract() -> None:
    amount, start, end = D("3600000.00"), date(2023, 10, 1), date(2026, 9, 30)
    days = recognised(SERVICE_DAYS, amount, start, start, end)
    assert len(days) == 36
    assert sum(days.values()) == amount
    upfront = recognised(ANNUAL_SLICES, amount, start, start, end)
    assert upfront == {
        "2023-10": D("1202189.78"),
        "2024-10": D("1198905.11"),
        "2025-10": D("1198905.11"),
    }
    late = recognised(ANNUAL_SLICES, amount, date(2024, 12, 15), start, end)
    assert late == {"2024-12": D("2401094.89"), "2025-10": D("1198905.11")}


def test_bad_class_and_non_customer_sector_are_refused(root: Path) -> None:
    unsaid = {"product": SUB, "class": "own_service", "confidence": 0.9, "reason": "x"}
    fin_run = run(root)
    for bad in (proposal(SUB, "subscription", True), proposal(SUB, "recurring", True), unsaid):
        with pytest.raises(ProductClassInvalid) as err:
            product_classes.propose(fin_run, "acme", [bad])
        assert err.value.code == "E877"
    with pytest.raises(CustomerMappingInvalid):
        customers.check_sector("non_customer", "customer A")


def test_confirming_a_sector_makes_a_non_customer_a_customer_again(classed: Path) -> None:
    people = ids(classed, "customers", "customer_id", "customer")
    customers.confirm(run(classed), "acme", [people["V"]], "Distribution", actor=USER)
    assert query(classed, "SELECT non_customer FROM customers WHERE customer = 'V'") == [
        {"non_customer": False}
    ]


def test_a_product_proposed_twice_is_refused_and_nothing_stored(root: Path) -> None:
    twice = [
        proposal(SUB, "own_service", True),
        proposal(SUB, "one_time", False),
    ]
    fin_run = run(root)
    with pytest.raises(ProductClassInvalid, match="proposed twice"):
        product_classes.propose(fin_run, "acme", twice)
    assert query(root, "SELECT * FROM product_classes WHERE status <> 'pending'") == []


def test_cli_refuses_products_with_another_kind_on_reject(root: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["review", "reject", "acme", "1", "--customers", "--products"],
        env={"FIN_DATA_DIR": str(root)},
    )
    assert result.exit_code == 2
    assert "take no other review option" in result.output


def test_cli_refuses_class_without_products(root: Path) -> None:
    result = CliRunner().invoke(
        app,
        ["review", "confirm", "acme", "1", "--class", "resale"],
        env={"FIN_DATA_DIR": str(root)},
    )
    assert result.exit_code == 2
    assert "--class applies to --products" in result.output


def many(key: str, value: str) -> dict[str, Any]:
    shared = {"class": "manufactured", "recurring": False, "confidence": 0.9, "reason": "made"}
    return {key: value, **shared}


def test_one_proposal_covers_the_products_of_a_pattern_or_a_stock_group(root: Path) -> None:
    proposals = [proposal(SUB, "own_service", True), many("pattern", "add*"), many("pattern", "*")]
    stored = product_classes.propose(run(root), "acme", proposals)

    rows = product_classes.list_products(run(root), "acme")
    assert stored == len(rows)
    assert {r["status"] for r in rows} == {"proposed"}
    assert {r["product"]: r["class"] for r in rows if r["product"] in (SUB, ADDON)} == {
        SUB: "own_service",
        ADDON: "manufactured",
    }
    with pytest.raises(ProductClassInvalid, match="no product without a decision has the pattern"):
        product_classes.propose(run(root), "acme", [many("pattern", "zz*")])
    with pytest.raises(ProductClassInvalid, match="has the stock_group 'Spares'"):
        product_classes.propose(run(root), "acme", [many("stock_group", "Spares")])


def test_goods_the_company_makes_are_confirmed_rejected_and_counted_as_their_class(
    root: Path,
) -> None:
    product_classes.propose(run(root), "acme", [many("product", SUB)])
    found = ids(root, "product_classes", "product_class_id", "product")
    [row] = product_classes.confirm(run(root), "acme", [found[SUB]], actor=USER)

    assert (row["class"], row["status"]) == ("manufactured", "confirmed")
    shown = {r["product"]: r["class"] for r in product_classes.list_products(run(root), "acme")}
    assert shown[SUB] == "manufactured"
    sales = f"SELECT DISTINCT class FROM sales_lines WHERE product = '{SUB}'"
    assert query(root, sales) == [{"class": "manufactured"}]
    [row] = product_classes.reject(run(root), "acme", [found[SUB]], actor=USER)
    assert row["class"] is None

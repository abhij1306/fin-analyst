"""Audit fixes DILIG-3, 4, 7, 9, 11, 13 and SURFACE-14: one registry of analysis tables
(`fin.diligence.analysis_tables`) that `fin analytics`, the reports, the databook and the Analyses
screen read; every table names its basis and its rules, a figure not confirmed prints its evidence
class, missing is n/a; the stock register can be requested; quantities print with their unit.
Synthetic rows only: no database is built here."""

from decimal import Decimal
from pathlib import Path

import pytest

from fin.audit.errors import FinError
from fin.config import Display
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import analyses, requests
from fin.diligence.analysis_tables import ANALYSES, BY_NAME, SHOWN, Analysis
from fin.report import dd_tables, fdd_tables
from fin.report.analyses_section import analyses_section
from fin.report.tables import metric_text

RUPEES = Display("rupees", 2, "minus", "INR")


def outputs_of(name: str) -> frozenset[str]:
    return BY_NAME[name].outputs


def test_the_fixed_asset_tables_reach_analytics_the_screen_and_the_databook() -> None:
    for name in ("fa_additions", "fa_depreciation"):
        assert outputs_of(name) >= SHOWN


def test_the_databook_carries_the_margins_halves_trail_profile_and_ties() -> None:
    databook = {a.name for a in ANALYSES if "databook" in a.outputs}
    wanted = {"margin_by", "margin_bridge", "halves", "halves_vs_year", "stub_vs_prior", "trail",
              "profile", "fa_additions", "fa_depreciation", "retention_bridge", "run_rate",
              "cohorts", "products", "pvm", "checks"}  # fmt: skip
    assert wanted <= databook


def test_every_table_names_its_basis_and_only_known_rules() -> None:
    assert len({a.name for a in ANALYSES}) == len(ANALYSES)
    for a in ANALYSES:
        assert a.title and a.basis, a.name
        assert a.outputs, a.name
    with pytest.raises(FinError) as raised:
        Analysis("x", "X", "x", ("period",), "b", rules=("no_such_rule",))
    assert raised.value.code == "E710"


def table(name: str, rows: list[dict[str, object]], rules: list[str]) -> dict[str, object]:
    a = BY_NAME[name]
    return {"name": name, "title": a.title, "basis": a.basis, "rules": rules, "rows": rows}


def test_the_report_section_names_basis_rules_class_and_missing() -> None:
    row = {c: None for c in BY_NAME["retention_bridge"].columns}
    row |= {"period": "FY25", "prior_revenue": Decimal("1000.00"), "class": "management"}
    rule = "late_billing_months = 6 (fin's default)"
    text = analyses_section(
        [table("retention_bridge", [row], [rule]), table("fa_additions", [], [])], RUPEES
    )
    assert f"### {BY_NAME['retention_bridge'].title}" in text
    assert f"Basis: {BY_NAME['retention_bridge'].basis}. Rules: {rule}." in text
    assert "management" in text
    assert "n/a" in text
    assert "| 0 |" not in text
    assert f"No rows in the loaded data: {BY_NAME['fa_additions'].title}." in text


def test_analytics_text_prints_the_same_caption() -> None:
    row = {c: None for c in BY_NAME["fa_depreciation"].columns} | {"period": "FY25"}
    lines = analyses.text_lines([table("fa_depreciation", [row], [])], str)
    found = BY_NAME["fa_depreciation"]
    assert lines[0] == f"{found.title}: Basis: {found.basis}."
    assert "n/a" in lines[2]


def test_the_walk_and_net_debt_print_a_class_that_is_not_confirmed() -> None:
    walk = {k: Decimal("10.00") for k in ("ebitda", "adjustments", "adjusted_ebitda",
            "non_cash_and_other", "working_capital_change", "taxes_paid", "other_operating",
            "cfo", "capex", "free_cash_flow")}  # fmt: skip
    walk |= {"period": "FY25", "cash_conversion": None, "adjusted_cash_conversion": None,
             "class": "management"}  # fmt: skip
    assert "(management)" in dd_tables.walk_table({"walk": [walk]}, RUPEES)
    debt = {"period": "FY25", "cash": Decimal(1), "debt": Decimal(2), "debt_like": None,
            "net_debt": Decimal(1), "proposed_items": None, "proposed_item_count": 0,
            "unclassified_ledgers": 0, "trial_balance_file": "tb.xlsx",
            "class": "inference"}  # fmt: skip
    text = fdd_tables.net_debt_table({"stub": None, "net_debt": {"net_debt": [debt]}}, RUPEES)
    assert "(inference)" in text
    confirmed = fdd_tables.net_debt_table(
        {"stub": None, "net_debt": {"net_debt": [debt | {"class": "confirmed"}]}}, RUPEES
    )
    assert "(confirmed)" not in confirmed


def test_the_request_list_can_ask_for_the_stock_register(tmp_path: Path) -> None:
    own = tmp_path / "data_pack.toml"
    own.write_text(
        '[stock]\ntitle = "Stock register"\nkind = "stock"\nperiods = "annual"\n'
        'priority = "high"\n',
        encoding="utf-8",
    )
    [item] = requests.read_items(own)
    assert item.kind == "stock"


def test_a_quantity_metric_prints_its_unit_of_measure() -> None:
    assert metric_text("quantity", Decimal("1200"), None, measure="tonnes") == "1200 tonnes"
    per_unit = metric_text("per_unit", Decimal("450.5"), None, measure="tonne")
    assert per_unit == "₹450.50 per tonne"
    assert metric_text("quantity", None, None, measure="tonnes") == "n/a"


def test_a_company_with_no_engagement_reads_no_analysis_table(tmp_path: Path) -> None:
    path = tmp_path / "acme.duckdb"
    ensure_database(path, "company")
    with connect(path) as con:
        for output in ("health", "reports", "analytics", "databook", "screen"):
            assert analyses.read(con, tmp_path, "acme", output) == []

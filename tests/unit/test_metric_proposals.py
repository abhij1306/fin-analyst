"""Saved metrics proposed and confirmed (SPEC-23 row 3): a proposal is not in `metrics` until the
user confirms it; units (times prints "2.35x", mixed units refused); before() and quarter_before();
the health report shows a confirmed metric under its category (a new one is its own section);
status and the Metrics screen count proposals, and the screen's buttons pass actor `user`."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import SavedMetricInvalid, SavedMetricStatus
from fin.audit.logger import Run
from fin.audit.trace import metric_trace
from fin.config import DEFAULT_CONFIG_TOML, load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.metrics.saved import decide, list_metrics, propose, proposed_count, remove_metric
from fin.paths import audit_db_path, company_db_path
from fin.report.data import collect
from fin.report.render import sections
from fin.report.sections import category_rows
from fin.report.tables import metric_value_text
from tests.unit.question_fixtures import copy_root, make_template

pytestmark = pytest.mark.timeout(240)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at, period_end) VALUES ('fy24.xlsx', 'y', 1, 'FY24', "
            "'standalone', 'loaded', 'archive/fy24.xlsx', 'r', now(), DATE '2024-03-31')"
        )
        [(raw_id,)] = con.execute(
            "INSERT INTO raw_values (doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (2, 'FS', 'B2', "
            "'profit_and_loss', '', 'Revenue from operations', '800.00', '(Rs.)', 1, 'r') "
            "RETURNING raw_id"
        ).fetchall()
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (?, 2, 'revenue', 'FY24', "
            "DATE '2024-03-31', 'standalone', 800.00, true, 'r', 'FY24', 12)",
            [raw_id],
        )
    return root


@pytest.fixture
def root(data_root: Path, template: Path) -> Path:
    copied = copy_root(template, data_root)
    (copied / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return copied


def run(root: Path) -> Run:
    return Run("metric", {}, root)


def offer(root: Path, name: str, formula: str, unit: str = "ratio", **given: Any) -> dict[str, Any]:
    kw = {"label": name.title(), "category": "cash_flow", "definition": "D.", "company": "acme"}
    return propose(run(root), name, formula, unit=unit, actor=CLAUDE, **(kw | given))


def values(root: Path, metric: str) -> list[tuple[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(
            "SELECT period, value FROM metrics WHERE metric = ? ORDER BY period", [metric]
        ).fetchall()


def test_a_proposal_is_not_computed_until_the_user_confirms_it(root: Path) -> None:
    proposed = offer(root, "cash_conv", "cfo / revenue")

    assert proposed["status"] == "proposed"
    assert proposed["values"] == {
        "acme": [
            {"period": "FY24", "scope": "standalone", "value": None},
            {"period": "FY25", "scope": "standalone", "value": "0.250000"},
        ]
    }
    assert "fin metric confirm cash_conv --company acme" in proposed["next"]
    assert values(root, "cash_conv") == []
    assert proposed_count(root, "acme") == 1

    decided = decide(run(root), "cash_conv", "confirmed", "acme", actor=USER)

    assert (decided["status"], decided["actor"], decided["on_request"]) == (
        "confirmed",
        USER,
        False,
    )
    assert values(root, "cash_conv") == [("FY24", None), ("FY25", Decimal("0.250000"))]
    assert proposed_count(root, "acme") == 0
    again = run(root)
    with pytest.raises(SavedMetricStatus):
        decide(again, "cash_conv", "rejected", "acme", actor=USER)


def test_a_rejected_metric_stays_with_its_run_and_is_never_computed(root: Path) -> None:
    proposer = run(root)
    propose(proposer, "x_ratio", "cfo / revenue", unit="ratio", label="X", category="cash_flow",
            definition="D.", company="acme", actor=CLAUDE)  # fmt: skip
    decide(run(root), "x_ratio", "rejected", "acme", actor=CLAUDE)

    [listed] = list_metrics(root, "acme")
    assert (listed["status"], listed["actor"], listed["on_request"]) == ("rejected", CLAUDE, True)
    assert listed["run_id"] == proposer.run_id
    assert values(root, "x_ratio") == []
    with pytest.raises(SavedMetricInvalid):
        offer(root, "x_ratio", "cfo / revenue")
    remover = run(root)
    with pytest.raises(SavedMetricStatus):
        remove_metric(remover, "x_ratio", "acme", actor=USER)


def test_times_prints_as_times_and_count_as_a_number(root: Path) -> None:
    offer(root, "rev_cover", "revenue / (cfo * 1.7)", unit="times")
    decide(run(root), "rev_cover", "confirmed", "acme", actor=USER)
    data = collect(root, "acme", "standalone")
    display = load_config(root).display

    value = dict(values(root, "rev_cover"))["FY25"]
    assert metric_value_text(data, "rev_cover", value, display) == "2.35x"
    assert data["metric_info"]["rev_cover"]["times"] is True


@pytest.mark.parametrize(
    ("formula", "unit", "message"),
    [
        ("revenue + receivable_days", "rupees", "it adds or subtracts rupees and days"),
        ("cfo - ebitda_margin", "rupees", "it adds or subtracts rupees and ratio"),
        ("cfo", "ratio", "it gives rupees, not ratio"),
        ("cfo / revenue + cfo", "rupees", "it adds or subtracts a product or quotient and rupees"),
        ("before(before(revenue))", "rupees", "before() inside before()"),
        ("roe / ttm_revenue", "ratio", "mixes annual-only and quarter-only"),
    ],
)
def test_what_a_formula_cannot_do(root: Path, formula: str, unit: str, message: str) -> None:
    with pytest.raises(SavedMetricInvalid) as error:
        offer(root, "bad", formula, unit=unit)

    assert message in str(error.value)
    assert list_metrics(root, "acme") == []


def test_before_is_the_year_before_and_traces_to_it(root: Path) -> None:
    offer(root, "rev_growth", "revenue / before(revenue) - 1", periods="annual")
    decide(run(root), "rev_growth", "confirmed", "acme", actor=USER)

    assert values(root, "rev_growth") == [("FY24", None), ("FY25", Decimal("0.250000"))]
    ensure_database(audit_db_path(root), "audit")
    [scope] = metric_trace(root, "acme", "rev_growth", "FY25")["scopes"]
    assert sorted((i["account"], i["input_fiscal_year"]) for i in scope["inputs"]) == [
        ("revenue", "FY24"),
        ("revenue", "FY25"),
    ]


def test_quarter_before_is_for_quarters_only(root: Path) -> None:
    proposed = offer(root, "rev_qoq", "revenue / quarter_before(revenue) - 1")

    assert proposed["periods"] == "quarter"
    with pytest.raises(SavedMetricInvalid) as error:
        offer(root, "rev_qoq_a", "revenue / quarter_before(revenue)", periods="annual")
    assert "use --periods quarter" in str(error.value)


def test_the_report_shows_a_confirmed_metric_under_its_category(root: Path) -> None:
    offer(root, "cash_conv", "cfo / revenue", category="cash_flow")
    offer(root, "own_measure", "cfo / revenue", category="plant_measures")
    offer(root, "named_own", "cfo / revenue", category="company_measures")
    proposed_only = offer(root, "not_yet", "cfo / revenue", category="cash_flow")
    decide(run(root), "cash_conv", "confirmed", "acme", actor=USER)
    decide(run(root), "own_measure", "confirmed", "acme", actor=USER)
    decide(run(root), "named_own", "confirmed", "acme", actor=USER)
    data = collect(root, "acme", "standalone")

    assert ("metric", "cash_conv") in category_rows(data, "cash_flow")
    assert category_rows(data, "company_measures") == [("metric", "named_own")]
    assert category_rows(data, "plant_measures") == [("metric", "own_measure")]
    assert {"company_measures", "plant_measures"} <= set(sections(data))
    assert proposed_only["metric"] not in data["metric_info"]

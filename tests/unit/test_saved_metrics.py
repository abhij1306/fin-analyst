"""Saved metrics (fin.metrics.saved, `fin metric`): once confirmed, computed with the built-in
metrics, in metric_definitions under their category, traced in metric_inputs, and in the Excel
export and the analytics tables the dashboards read (SPEC-07 criterion 3, SPEC-23 row 3)."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from fin.actor import CLAUDE, USER
from fin.audit.errors import SavedMetricInvalid, SavedMetricUnknown, SqlFailed
from fin.audit.logger import Run
from fin.config import DEFAULT_CONFIG_TOML
from fin.db.conn import connect
from fin.db.schema import ensure_database, views_behind
from fin.metrics.export import refresh_analytics
from fin.metrics.saved import decide, list_metrics, propose
from fin.paths import analytics_db_path, audit_db_path, company_db_path, dictionary_db_path
from fin.playbook.entries import NewEntry
from fin.query.write import write_sql
from fin.services import playbook
from fin.workbook import export_workbook
from tests.unit.question_fixtures import add_company, copy_root, make_template

pytestmark = pytest.mark.timeout(240)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_template(tmp_path_factory)


@pytest.fixture
def root(data_root: Path, template: Path) -> Path:
    copied = copy_root(template, data_root)
    (copied / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return copied


def run(root: Path) -> Run:
    return Run("metric", {}, root)


def add_metric(
    adder: Run, name: str, formula: str, unit: str, definition: str, company: str | None
) -> dict[str, Any]:
    """Propose and confirm, as the Metrics screen's Add form does."""
    proposed = propose(adder, name, formula, unit=unit, label=name, category="cash_flow",
                       definition=definition, company=company, actor=USER)  # fmt: skip
    return proposed | decide(adder, name, "confirmed", company, actor=USER)


def rows(root: Path, sql: str, company: str = "acme") -> list[Any]:
    with connect(company_db_path(root, company)) as con:
        return con.execute(sql).fetchall()


def value(root: Path, metric: str, company: str = "acme") -> Any:
    found = rows(root, f"SELECT value FROM metrics WHERE metric = '{metric}'", company)
    return found[0][0] if found else "absent"


def test_a_saved_metric_is_in_metrics_definitions_and_inputs(root: Path) -> None:
    result = add_metric(
        run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "Cash per revenue.", "acme"
    )

    assert result["periods"] == "annual"
    assert rows(
        root,
        "SELECT period, scope, value, unit, category FROM metrics WHERE metric = 'cfo_to_revenue'",
    ) == [("FY25", "standalone", Decimal("0.250000"), "ratio", "cash_flow")]
    assert rows(
        root,
        "SELECT category, unit, definition, formula FROM metric_definitions "
        "WHERE metric = 'cfo_to_revenue'",
    ) == [("cash_flow", "ratio", "Cash per revenue.", "cfo / revenue")]
    assert rows(
        root,
        "SELECT account, fact_id, value FROM metric_inputs "
        "WHERE metric = 'cfo_to_revenue' ORDER BY account",
    ) == [("cfo", 2, Decimal("250.00")), ("revenue", 1, Decimal("1000.00"))]
    assert value(root, "ebitda_margin") is None
    assert value(root, "receivable_days") == Decimal("73.000000")


def test_a_confirmed_metric_leaves_the_views_current(root: Path) -> None:
    """fin rewrote saved_metrics_wide itself: the next command does not take it for a view changed
    outside fin and re-create every view."""
    add_metric(run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "Cash per revenue.", "acme")

    with connect(company_db_path(root, "acme")) as con:
        assert not views_behind(con, "company")


def test_accounts_numbers_and_brackets_and_a_missing_input(root: Path) -> None:
    add_metric(
        run(root), "debtor_days", "trade_receivables * 365 / revenue", "days", "Days.", "acme"
    )
    add_metric(run(root), "gross", "(revenue - cost_of_materials) / revenue", "ratio", "G.", "acme")
    add_metric(
        run(root), "rec_less_pay", "trade_receivables - trade_payables", "rupees", "R.", "acme"
    )
    add_metric(run(root), "neg", "-cfo / (revenue - 1000)", "ratio", "Zero divisor.", "acme")

    assert value(root, "debtor_days") == Decimal("73.000000")
    assert value(root, "gross") == Decimal("0.400000")
    assert value(root, "rec_less_pay") is None
    assert value(root, "neg") is None
    assert rows(
        root,
        "SELECT fact_id FROM metric_inputs WHERE metric = 'rec_less_pay' "
        "AND account = 'trade_payables'",
    ) == [(None,)]


def test_a_saved_metric_can_use_one_saved_before_it(root: Path) -> None:
    add_metric(run(root), "cash_conv", "cfo / revenue", "ratio", "C.", "acme")
    result = add_metric(run(root), "cash_conv_pct", "cash_conv * 100", "ratio", "C%.", "acme")

    assert result["uses"] == ["cash_conv"]
    assert value(root, "cash_conv_pct") == Decimal("25.000000")
    remover = run(root)
    with pytest.raises(SavedMetricUnknown) as error:
        decide(remover, "cash_conv", "withdrawn", "acme", actor=USER)
    assert (
        str(error.value)
        == "E507: cash_conv is still named by metric cash_conv_pct; withdraw those first"
    )


def test_it_reaches_the_excel_export_and_the_dashboard_tables(root: Path) -> None:
    add_metric(run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "Cash per revenue.", "acme")
    ensure_database(audit_db_path(root), "audit")

    refresh_analytics(run(root))
    book = load_workbook(export_workbook(root, "acme"))

    with connect(analytics_db_path(root)) as con:
        assert con.execute(
            "SELECT company, period, value, category FROM metrics WHERE metric = 'cfo_to_revenue'"
        ).fetchall() == [("acme", "FY25", Decimal("0.250000"), "cash_flow")]
        assert con.execute(
            "SELECT formula FROM metric_definitions WHERE metric = 'cfo_to_revenue'"
        ).fetchall() == [("cfo / revenue",)]
    sheet = book["Metrics"]
    [line] = [r for r in sheet.iter_rows(values_only=True) if "cfo_to_revenue" in r]
    assert line[1] == "cash_flow"
    assert 0.25 in line


def test_a_shared_metric_reaches_every_company_and_a_later_one(root: Path) -> None:
    add_company(root, "bravo")
    result = add_metric(run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "C.", None)
    add_company(root, "charlie")

    assert result["companies"] == ["acme", "bravo"]
    for company in ("acme", "bravo", "charlie"):
        assert value(root, "cfo_to_revenue", company) == Decimal("0.250000"), company
    assert [m["metric"] for m in list_metrics(root, None)] == ["cfo_to_revenue"]
    assert [(m["metric"], m["shared"], m["status"]) for m in list_metrics(root, "charlie")] == [
        ("cfo_to_revenue", True, "confirmed")
    ]

    decide(run(root), "cfo_to_revenue", "withdrawn", None, actor=USER)

    assert value(root, "cfo_to_revenue", "bravo") == "absent"
    assert [(m["metric"], m["status"], m["actor"]) for m in list_metrics(root, None)] == [
        ("cfo_to_revenue", "withdrawn", USER)
    ]


def test_a_company_is_not_created_without_the_shared_metrics(root: Path) -> None:
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO saved_metrics (metric, unit, periods, label, category, definition, "
            "formula, status, actor, on_request, added_at, run_id) VALUES ('gone', 'ratio', "
            "'all', 'Gone', 'user', 'G.', 'gone_account / revenue', 'confirmed', 'user', false, "
            "now(), 'r')"
        )

    with pytest.raises(SavedMetricInvalid):
        add_company(root, "bravo")

    assert not company_db_path(root, "bravo").exists()


def test_removing_a_company_metric(root: Path) -> None:
    add_metric(run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "C.", "acme")

    decide(run(root), "cfo_to_revenue", "withdrawn", "acme", actor=USER)

    assert value(root, "cfo_to_revenue") == "absent"
    assert rows(root, "SELECT count(*) FROM metric_definitions WHERE position > 2000") == [(0,)]


@pytest.mark.parametrize(
    ("name", "formula", "unit", "message"),
    [
        ("Bad Name", "cfo", "ratio", "E506: 'Bad Name' is not a metric name"),
        ("revenue", "cfo", "ratio", "E506: revenue is already a metric, an account or a measure"),
        ("trade_payables", "cfo", "ratio", "E506: trade_payables is already a metric"),
        ("x", "cfo", "percent", "E506: unknown unit 'percent'"),
        ("x", "cfo / nothing", "ratio", "'cfo / nothing' cannot be used: nothing is not"),
        ("x", "cfo; DROP TABLE facts", "ratio", "cannot be used: ';' is not allowed"),
        ("x", "(cfo / revenue", "ratio", "a bracket is not closed"),
        ("x", "cfo revenue", "ratio", "unexpected 'revenue'"),
        ("x", "cfo /", "ratio", "it ends too early"),
    ],
)  # fmt: skip
def test_what_cannot_be_saved(root: Path, name: str, formula: str, unit: str, message: str) -> None:
    adder = run(root)
    with pytest.raises(SavedMetricInvalid) as error:
        add_metric(adder, name, formula, unit, "D.", "acme")

    assert message in str(error.value)
    assert list_metrics(root, "acme") == []


def test_withdrawing_an_unknown_metric(root: Path) -> None:
    remover = run(root)
    with pytest.raises(SavedMetricUnknown) as error:
        decide(remover, "nothing", "withdrawn", "acme", actor=USER)

    assert str(error.value) == "E507: no metric nothing saved for acme (`uv run fin metric list`)"


def test_sql_write_does_not_change_saved_metrics(root: Path) -> None:
    writer = run(root)
    with pytest.raises(SqlFailed) as error:
        write_sql(writer, "acme", "DELETE FROM saved_metrics")

    assert "use `fin metric propose`" in str(error.value)


def test_a_metric_a_confirmed_playbook_entry_names_is_not_withdrawn(root: Path) -> None:
    add_metric(run(root), "cfo_to_revenue", "cfo / revenue", "ratio", "C.", "acme")
    ensure_database(audit_db_path(root), "audit")
    new = NewEntry("Summary rows", "show cash conversion", "reporting", "all",
                   "report_key_metrics", "cfo_to_revenue", "2026-12-01")  # fmt: skip
    assert playbook.add_entry(root, new, via="cli", actor=USER).ok

    with pytest.raises(SavedMetricUnknown, match="still named by playbook P-001"):
        decide(run(root), "cfo_to_revenue", "withdrawn", "acme", actor=USER)

    assert value(root, "cfo_to_revenue") == Decimal("0.250000")


def test_every_change_of_a_metric_is_a_change_row_with_its_actor(root: Path) -> None:
    proposer, decider, withdrawer = run(root), run(root), run(root)
    propose(proposer, "cash_conv", "cfo / revenue", unit="ratio", label="C", category="cash_flow",
            definition="D.", company="acme", actor=CLAUDE)  # fmt: skip
    decide(decider, "cash_conv", "confirmed", "acme", actor=USER)
    decide(withdrawer, "cash_conv", "withdrawn", "acme", actor=CLAUDE)

    found = [(r["store"], r["item"], r["company"], r["action"], r["actor"], r["on_request"])
             for d in (proposer, decider, withdrawer)
             for t, r in d._records if t == "item_changes"]  # fmt: skip
    assert found == [
        ("metric", "cash_conv", "acme", "proposed", CLAUDE, False),
        ("metric", "cash_conv", "acme", "confirmed", USER, False),
        ("metric", "cash_conv", "acme", "withdrawn", CLAUDE, True),
    ]
    with pytest.raises(SavedMetricInvalid, match="cash_conv"):
        add_metric(run(root), "cash_conv", "cfo / revenue", "ratio", "Again.", "acme")

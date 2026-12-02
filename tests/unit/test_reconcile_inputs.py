"""A reconciliation's current inputs are kept while the tables it reads are unchanged
(`fin.reconcile.inputs`), across writes to any other table. The registry names every table each
reconciliation module names (the statements each one runs are checked in test_reconcile_d4).
These tests count calls, never time."""

import inspect
import re
from pathlib import Path
from typing import Any

import pytest

from fin import reconcile
from fin.db.conn import connect
from fin.db.reach import words
from fin.db.schema import ensure_database
from fin.reconcile.base import Computed
from fin.reconcile.inputs import INPUTS, RULE_INPUTS, fingerprint

REPO = Path(__file__).resolve().parents[2]
HELPERS = [
    REPO / "src/fin/reconcile/base.py",
    REPO / "src/fin/reconcile/bank_lines.py",
    REPO / "src/fin/diligence/mask.py",
]
STATED = (
    "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, scope, "
    "value, reason, actor, status, run_id, stated_at) VALUES ('revenue', 'FY25', 'FY25', 12, "
    "DATE '2025-03-31', 'standalone', 5, 'r', 'user', 'stated', 'r0', now())"
)
MAPPING = (
    "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
    "VALUES ('Sales', 'confirmed', 'revenue', 'r0', now())"
)


@pytest.fixture
def company(tmp_path: Path) -> Path:
    path = tmp_path / "companies" / "acme.duckdb"
    ensure_database(path, "company")
    return path


def _catalogue(path: Path) -> set[str]:
    with connect(path) as con:
        return {
            row[0]
            for row in con.execute(
                "SELECT table_name FROM duckdb_tables() WHERE NOT internal "
                "UNION SELECT view_name FROM duckdb_views() WHERE NOT internal"
            ).fetchall()
        }


def test_every_reconciliation_has_its_inputs() -> None:
    assert set(INPUTS) == set(reconcile.RECONCILIATIONS)


def test_each_module_names_only_its_reconciliations_inputs(company: Path) -> None:
    names = _catalogue(company)
    for name, (compute, applies) in reconcile.RECONCILIATIONS.items():
        files = {Path(inspect.getfile(compute)), Path(inspect.getfile(applies))}
        files.discard(REPO / "src/fin/reconcile/__init__.py")
        named = {w for path in files for w in words(path.read_text(encoding="utf-8"))} & names
        assert named - INPUTS[name] == set(), name
    helpers = {w for path in HELPERS for w in words(path.read_text(encoding="utf-8"))} & names
    assert helpers - set().union(*INPUTS.values()) == set()


def _fake(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def run(con: Any, company: str, engagement: dict[str, Any], period: str) -> Computed:
        calls.append(period)
        return Computed([], 1, None)

    monkeypatch.setitem(reconcile.RECONCILIATIONS, "fake", (run, lambda *_: True))
    monkeypatch.setitem(INPUTS, "fake", INPUTS["gl_vs_tb"])
    monkeypatch.setitem(RULE_INPUTS, "fake", RULE_INPUTS["gl_vs_tb"])
    return calls


def _now(path: Path) -> tuple[str | None, object]:
    engagement = {"engagement_id": 1}
    with connect(path) as con:
        assert reconcile.applies(con, engagement, "fake", "FY25")
        return reconcile.now(con, "acme", engagement, "fake", "FY25")


def _write(path: Path, sql: str) -> None:
    with connect(path, write=True) as con:
        con.execute(sql)


def test_a_write_to_a_table_it_does_not_read_keeps_the_reconciliation(
    company: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake(monkeypatch)
    first = _now(company)
    _write(company, STATED)
    assert _now(company) == first
    assert calls == ["FY25"]


def test_a_write_to_a_table_it_reads_works_it_out_again(
    company: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake(monkeypatch)
    _now(company)
    with connect(company) as con:
        before = fingerprint(con, "fake")
    _write(company, MAPPING)
    with connect(company) as con:
        assert fingerprint(con, "fake") != before
    _now(company)
    assert calls == ["FY25", "FY25"]


def test_a_write_connection_always_works_it_out(
    company: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fake(monkeypatch)
    engagement = {"engagement_id": 1}
    for _ in range(2):
        with connect(company, write=True) as con:
            reconcile.now(con, "acme", engagement, "fake", "FY25")
    assert calls == ["FY25", "FY25"]


READS = re.compile(r'values\.(?:read|days)\(con, "(\w+)"\)|values\.(query_threshold)\(con\)')


def _rules_named(paths: set[Path]) -> set[str]:
    text = "".join(path.read_text(encoding="utf-8") for path in paths)
    return {a or b for a, b in READS.findall(text)}


def test_each_module_reads_only_its_reconciliations_rules() -> None:
    for name, (compute, applies) in reconcile.RECONCILIATIONS.items():
        files = {Path(inspect.getfile(compute)), Path(inspect.getfile(applies))}
        assert _rules_named(files) <= RULE_INPUTS[name], name
        assert "query_threshold" in RULE_INPUTS[name], name
    assert _rules_named({REPO / "src/fin/reconcile/bank_lines.py"}) <= RULE_INPUTS["bank_vs_tb"]


def _rule(path: Path, name: str, value: str) -> None:
    _write(path, f"UPDATE rule_values SET value = '{value}', source = 'test' WHERE rule = '{name}'")


@pytest.mark.parametrize(
    ("rule", "value", "changes"),
    [
        ("invoice_due_days", "120", True),
        ("query_threshold", "5000", True),
        ("report_years", "3", False),
        ("round_unit", "1000", False),
    ],
)
def test_only_a_rule_it_reads_changes_its_fingerprint(
    tmp_path: Path, rule: str, value: str, changes: bool
) -> None:
    bare = tmp_path / "acme.duckdb"
    ensure_database(bare, "company")
    with connect(bare) as con:
        before = fingerprint(con, "bank_vs_invoices")
    _rule(bare, rule, value)
    with connect(bare) as con:
        assert (fingerprint(con, "bank_vs_invoices") != before) is changes


def test_a_rule_it_reads_that_keeps_its_value_from_another_source_changes_its_fingerprint(
    tmp_path: Path,
) -> None:
    bare = tmp_path / "acme.duckdb"
    ensure_database(bare, "company")
    with connect(bare) as con:
        before = fingerprint(con, "bank_vs_invoices")
    _write(bare, "UPDATE rule_values SET source = 'playbook P-001' WHERE rule = 'fx_rate_band'")
    with connect(bare) as con:
        assert fingerprint(con, "bank_vs_invoices") != before

"""Reads the screens repeat are computed once per state of the company database
(`fin.db.conn.remembered`), and again after any write; a copy of a message keeps both wordings.
These tests count the expensive calls, never the time they take."""

import copy
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import ReconCannotRun
from fin.dataroom.scan import plan_json
from fin.db import rows as db_rows
from fin.db.conn import connect, remembered, remembered_file, utcnow
from fin.db.rows import fetch_dicts, insert_rows, remembered_dicts
from fin.db.schema import ensure_database
from fin.reconcile.inputs import INPUTS
from fin.wording import Worded, on_screen


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "t.duckdb"
    with connect(path, write=True) as con:
        con.execute("CREATE TABLE t (v INTEGER)")
        con.execute("INSERT INTO t VALUES (1)")
    return path


def counted(calls: list[int], value: Any) -> Any:
    calls.append(1)
    return value


def test_a_read_is_computed_once_until_a_write(db: Path) -> None:
    calls: list[int] = []
    for _ in range(3):
        with connect(db) as con:
            assert remembered(con, "k", lambda: counted(calls, [1])) == [1]
    assert len(calls) == 1
    with connect(db, write=True) as con:
        con.execute("INSERT INTO t VALUES (2)")
    with connect(db) as con:
        remembered(con, "k", lambda: counted(calls, [1, 2]))
        assert remembered(con, "other key", lambda: counted(calls, 0)) == 0
    assert len(calls) == 3


def test_a_write_connection_computes_every_time(db: Path) -> None:
    calls: list[int] = []
    with connect(db, write=True) as con:
        remembered(con, "w", lambda: counted(calls, 1))
        remembered(con, "w", lambda: counted(calls, 1))
    assert len(calls) == 2


def test_each_caller_gets_its_own_copy(db: Path) -> None:
    with connect(db) as con:
        first = remembered(con, "c", lambda: [{"v": 1}])
        first[0]["v"] = 99
        assert remembered(con, "c", lambda: [{"v": 1}]) == [{"v": 1}]


def test_a_refusal_is_kept_with_its_message(db: Path) -> None:
    error = ReconCannotRun("no trial balance").with_context(period="FY25")
    with connect(db) as con:
        remembered(con, "e", lambda: (None, error))
        _, kept = remembered(con, "e", lambda: (None, None))
    assert isinstance(kept, ReconCannotRun)
    assert kept.code == error.code
    assert str(kept) == str(error)


def test_remembered_rows_query_once_per_state(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fetch(con: Any, sql: str, params: Any = None) -> list[dict[str, Any]]:
        calls.append(sql)
        return fetch_dicts(con, sql, params)

    monkeypatch.setattr(db_rows, "fetch_dicts", fetch)
    for _ in range(2):
        with connect(db) as con:
            assert remembered_dicts(con, "SELECT sum(v) AS s FROM t WHERE v > ?", [0]) == [{"s": 1}]
            remembered_dicts(con, "SELECT sum(v) AS s FROM t WHERE v > ?", [5])
    assert len(calls) == 2


def test_insert_rows_adds_every_row_in_one_statement(db: Path) -> None:
    with connect(db, write=True) as con:
        con.execute("CREATE TEMP TABLE pairs (a VARCHAR, b INTEGER)")
        insert_rows(con, "pairs", [(f"r{i}", i) for i in range(300)])
        insert_rows(con, "pairs", [])
        assert con.execute("SELECT count(*), sum(b) FROM pairs").fetchone() == (300, 44850)


def test_diligence_views_read_period_figures_not_metrics_wide(tmp_path: Path) -> None:
    """The diligence views need one period's figures; metrics_wide compares periods and took
    several seconds to plan under each of them."""
    path = tmp_path / "c.duckdb"
    ensure_database(path, "company")
    with connect(path) as con:
        views = dict(con.execute("SELECT view_name, sql FROM duckdb_views()").fetchall())
    for name in ("engagement_periods", "adjusted_ebitda", "ebitda_to_cash", "margin_bridge"):
        assert "metrics_wide" not in views[name], name
    assert "period_figures" in views["metrics_wide"]


def test_a_copied_message_keeps_the_screen_wording() -> None:
    text = Worded("run `fin dataroom load`", "press Load")
    kept = copy.deepcopy(text)
    assert kept == text
    assert on_screen(kept) == "press Load"


def test_dataroom_plan_json_with_a_worded_next_step() -> None:
    from dataclasses import fields

    from fin.dataroom.scan import PlanRow

    row = PlanRow(*[None for _ in fields(PlanRow)])
    row = row.__class__(**{**row.__dict__, "next_step": Worded("cli step", "screen step")})
    assert '"next_step": "cli step"' in plan_json([row])


def test_a_reconciliation_is_worked_out_once_for_gates_and_plan(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gates, the plan and the Differences screen each ask for every reconciliation's current
    inputs; they are computed once per state of the database."""
    from fin import reconcile
    from fin.reconcile.base import Computed

    calls: list[str] = []

    def run(con: Any, company: str, engagement: dict[str, Any], period: str) -> Computed:
        calls.append(period)
        return Computed([], 1, None)

    monkeypatch.setitem(reconcile.RECONCILIATIONS, "fake", (run, lambda *_: True))
    monkeypatch.setitem(INPUTS, "fake", frozenset())
    engagement = {"engagement_id": 1, "query_threshold": 100}
    for _ in range(3):
        with connect(db) as con:
            assert reconcile.applies(con, engagement, "fake", "FY25")
            first = reconcile.now(con, "acme", engagement, "fake", "FY25")
            assert reconcile.current_hash(con, None, "acme", engagement, "fake", "FY25") == first[0]
    assert calls == ["FY25"]


def test_a_shared_database_read_is_kept_without_opening_the_file(tmp_path: Path) -> None:
    """The dictionary and audit reads every page's tab counts make: computed once per state of
    the file, again after a write, and not kept when the file changed while it was computed."""
    path = tmp_path / "shared" / "d.duckdb"
    path.parent.mkdir()
    with connect(path, write=True) as con:
        con.execute("CREATE TABLE t (v INTEGER)")
    calls: list[int] = []

    def count() -> int:
        calls.append(1)
        with connect(path) as con:
            row = con.execute("SELECT count(*) FROM t").fetchone()
        assert row is not None
        return int(row[0])

    assert [remembered_file(path, "n", count) for _ in range(3)] == [0, 0, 0]
    assert len(calls) == 1

    def count_then_write() -> int:
        found = count()
        with connect(path, write=True) as con:
            con.execute("INSERT INTO t VALUES (1)")
        return found

    assert remembered_file(path, "m", count_then_write) == 0
    assert remembered_file(path, "m", count) == 1
    assert len(calls) == 3


def test_a_company_database_is_always_opened(tmp_path: Path) -> None:
    """Opening a company database brings its rule values up to the playbook, so its reads are
    never kept without a connection."""
    path = tmp_path / "companies" / "acme.duckdb"
    calls: list[int] = []
    for _ in range(2):
        remembered_file(path, "k", lambda: counted(calls, 1))
    assert len(calls) == 2


def test_the_tab_counts_read_the_company_database_once_until_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fin.status
    from fin.audit.logger import Run
    from fin.paths import company_db_path
    from tests.engagement_root import engagement_root

    root = engagement_root(tmp_path)
    calls: list[int] = []
    real = fin.status._counts

    def counting(con: Any, diligence: Any) -> dict[str, int]:
        calls.append(1)
        return real(con, diligence)

    monkeypatch.setattr(fin.status, "_counts", counting)

    def queries() -> dict[str, int]:
        return fin.status.company_status(Run("status", {}, root), "acme")["diligence"]["queries"]

    first = [queries() for _ in range(3)]
    assert len(calls) == 1
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO accountant_queries (engagement_id, origin, status, question, sources, "
            "amount, period, created_run_id, created_at, status_run_id, status_at) VALUES "
            "(1, 'manual', 'draft', 'Why?', 'a.xlsx', 500000, 'FY25', 'r', ?, 'r', ?)",
            [utcnow(), utcnow()],
        )
    assert queries().get("draft", 0) == first[0].get("draft", 0) + 1
    assert len(calls) == 2


def test_the_gates_are_evaluated_once_until_the_database_or_what_they_read_outside_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Gates and Engagement screens, the plan and the tab counts share one evaluation; a change
    to the shared saved checks (the dictionary) or to the playbook evaluates again."""
    from fin.diligence import gates
    from fin.paths import company_db_path, dictionary_db_path, playbook_path
    from tests.engagement_root import engagement_root

    root = engagement_root(tmp_path)
    calls: list[int] = []
    real = gates._evaluate

    def counting(ctx: Any, full: bool) -> list[dict[str, Any]]:
        calls.append(1)
        return real(ctx, full)

    monkeypatch.setattr(gates, "_evaluate", counting)

    def evaluate_twice() -> None:
        with connect(company_db_path(root, "acme")) as con:
            first = gates.evaluate(gates.context(con, root, "acme"))
            assert gates.evaluate(gates.context(con, root, "acme")) == first

    evaluate_twice()
    evaluate_twice()
    assert len(calls) == 1
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute("CHECKPOINT")
    evaluate_twice()
    assert len(calls) == 2
    path = playbook_path(root)
    path.write_text((path.read_text(encoding="utf-8") if path.is_file() else "") + "\n")
    evaluate_twice()
    assert len(calls) == 3


def test_the_differences_are_read_once_until_a_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The view is built and queried once per state of the database: a second request reads the
    rows back; a write reads them again."""
    from fin.discrepancies import rows
    from fin.paths import company_db_path
    from tests.engagement_root import engagement_root

    root = engagement_root(tmp_path)
    calls: list[int] = []
    real = rows._rows

    def counting(*args: Any) -> list[dict[str, Any]]:
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(rows, "_rows", counting)
    first = rows.discrepancy_rows(root, "acme")["rows"]
    assert rows.discrepancy_rows(root, "acme")["rows"] == first
    assert len(calls) == 1
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("CHECKPOINT")
    rows.discrepancy_rows(root, "acme")
    assert len(calls) == 2

"""The stored tables (`fin.db.stored`): filled when what their views read changes, by fin or
from outside, once per command that wrote, never on a write that changes nothing they read; a
stored table dropped outside fin comes back. Counts fills, never time."""

import shutil
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.db import stored
from fin.db.conn import batch, connect, utcnow
from fin.db.schema import ensure_database, stored_tables
from fin.paths import company_db_path
from tests.engagement_root import engagement_root

STATE = (
    "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, scope, "
    "value, reason, actor, status, run_id, stated_at) "
    "VALUES ('revenue', 'FY25', 'FY25', 12, DATE '2025-03-31', 'standalone', ?, 'test', 'user', "
    "'stated', 'r1', ?)"
)
QUERY = (
    "INSERT INTO accountant_queries (engagement_id, origin, status, question, sources, amount, "
    "period, created_run_id, created_at, status_run_id, status_at) "
    "VALUES (1, 'manual', 'draft', 'Why?', 'a.xlsx', 500000, 'FY25', 'r', ?, 'r', ?)"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = engagement_root(tmp_path_factory.mktemp("built"))
    revenue(company_db_path(root, "acme"))
    return root


@pytest.fixture
def path(built: Path, tmp_path: Path) -> Path:
    """A copy of the folder built once, its stored tables filled."""
    return company_db_path(Path(shutil.copytree(built, tmp_path / "data")), "acme")


@pytest.fixture
def fills(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    real = stored.fill

    def counting(con: duckdb.DuckDBPyConnection) -> None:
        calls.append(1)
        real(con)

    monkeypatch.setattr(stored, "fill", counting)
    return calls


def revenue(path: Path) -> list[Any]:
    with connect(path) as con:
        return con.execute(
            "SELECT value FROM current_facts WHERE account = 'revenue' AND period = 'FY25'"
        ).fetchall()


def same_as_views(path: Path) -> None:
    with connect(path) as con:
        for name in stored_tables("company"):
            table = f"SELECT * FROM {name} EXCEPT ALL SELECT * FROM {name}_query"
            view = f"SELECT * FROM {name}_query EXCEPT ALL SELECT * FROM {name}"
            assert con.execute(table).fetchall() == [], name
            assert con.execute(view).fetchall() == [], name


def test_a_write_to_what_the_views_read_fills_the_tables_at_the_next_open(
    path: Path, fills: list[int]
) -> None:
    assert revenue(path) == []
    before = len(fills)
    with connect(path, write=True) as con:
        con.execute(STATE, [1000, utcnow()])
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
    assert len(fills) == before + 1
    revenue(path)
    assert len(fills) == before + 1
    same_as_views(path)


def test_a_write_to_a_table_the_views_do_not_read_fills_nothing(
    path: Path, fills: list[int]
) -> None:
    revenue(path)
    before = len(fills)
    with connect(path, write=True) as con:
        con.execute(QUERY, [utcnow(), utcnow()])
    revenue(path)
    assert len(fills) == before


def test_a_command_fills_once_when_it_ends(path: Path, fills: list[int]) -> None:
    revenue(path)
    before = len(fills)
    with batch():
        for value in (1000, 2000):
            with connect(path, write=True) as con:
                con.execute(STATE, [value, utcnow()])
        assert len(fills) == before
    assert len(fills) == before + 1
    revenue(path)
    assert len(fills) == before + 1


def test_a_write_outside_fin_is_noticed(path: Path, fills: list[int]) -> None:
    revenue(path)
    con = duckdb.connect(str(path))
    try:
        con.execute(STATE, [1500, utcnow()])
    finally:
        con.close()
    assert [float(v) for (v,) in revenue(path)] == [1500.0]
    same_as_views(path)


def test_a_stored_table_dropped_or_emptied_outside_fin_comes_back(path: Path) -> None:
    with connect(path, write=True) as con:
        con.execute(STATE, [1000, utcnow()])
    revenue(path)
    con = duckdb.connect(str(path))
    try:
        con.execute("DELETE FROM current_facts")
    finally:
        con.close()
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
    con = duckdb.connect(str(path))
    try:
        con.execute("DROP TABLE current_facts")
    finally:
        con.close()
    assert ensure_database(path, "company") is False
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
    same_as_views(path)

"""The stored tables (`fin.db.stored`): a write connection fills them when it releases the file,
only when its writes changed what they are made from; a reader never writes, and when they are
behind (a write outside fin) it reads the views instead; a stored table dropped outside fin comes
back. Counts fills and write opens, never time."""

import shutil
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.db import conn, stored
from fin.db.conn import connect, utcnow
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


@pytest.fixture
def write_opens(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Every open of a database file for writing, by any path through `fin.db.conn`."""
    opened: list[bool] = []
    real = conn._open

    def counting(path: Path, write: bool, retry: Any) -> duckdb.DuckDBPyConnection:
        if write:
            opened.append(True)
        return real(path, write, retry)

    monkeypatch.setattr(conn, "_open", counting)
    return opened


def outside(path: Path, sql: str, params: list[Any] | None = None) -> None:
    """A write by another tool: straight to the file, not through fin."""
    con = duckdb.connect(str(path))
    try:
        con.execute(sql, params or [])
    finally:
        con.close()


def revenue(path: Path) -> list[Any]:
    with connect(path) as con:
        return con.execute(
            "SELECT value FROM current_facts WHERE account = 'revenue' AND period = 'FY25'"
        ).fetchall()


def same_as_views(path: Path) -> None:
    """The stored tables themselves (`main.<name>`, not a reader's views) hold their views' rows."""
    with connect(path) as con:
        for name in stored_tables("company"):
            table = f"SELECT * FROM main.{name} EXCEPT ALL SELECT * FROM {name}_query"
            view = f"SELECT * FROM {name}_query EXCEPT ALL SELECT * FROM main.{name}"
            assert con.execute(table).fetchall() == [], name
            assert con.execute(view).fetchall() == [], name


def test_a_write_fills_the_tables_when_it_releases_the_file(path: Path, fills: list[int]) -> None:
    assert revenue(path) == []
    before = len(fills)
    with connect(path, write=True) as con:
        con.execute(STATE, [1000, utcnow()])
        assert len(fills) == before
    assert len(fills) == before + 1
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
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


def test_a_read_of_tables_behind_writes_nothing_and_gives_the_views_rows(
    path: Path, fills: list[int], write_opens: list[bool]
) -> None:
    revenue(path)
    outside(path, STATE, [1500, utcnow()])
    before = path.read_bytes()
    assert [float(v) for (v,) in revenue(path)] == [1500.0]
    with connect(path) as con:
        for name in stored_tables("company"):
            same = f"SELECT * FROM {name} EXCEPT ALL SELECT * FROM {name}_query"
            assert con.execute(same).fetchall() == [], name
    assert (fills, write_opens) == ([], [])
    assert path.read_bytes() == before


def test_the_next_write_of_fin_brings_tables_behind_up_to_date(
    path: Path, fills: list[int]
) -> None:
    revenue(path)
    outside(path, STATE, [1500, utcnow()])
    with connect(path, write=True) as con:
        con.execute(QUERY, [utcnow(), utcnow()])
    assert len(fills) == 1
    same_as_views(path)


def test_a_stored_table_dropped_or_emptied_outside_fin_comes_back(path: Path) -> None:
    with connect(path, write=True) as con:
        con.execute(STATE, [1000, utcnow()])
    outside(path, "DELETE FROM current_facts")
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
    outside(path, "DROP TABLE current_facts")
    assert ensure_database(path, "company") is False
    assert [float(v) for (v,) in revenue(path)] == [1000.0]
    same_as_views(path)

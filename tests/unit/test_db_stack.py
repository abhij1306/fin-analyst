"""The company view stack read from rows kept once per state of the file (`fin.db.stack`): the
same rows as the views, only on a read-only connection, only the views a query reaches."""

from pathlib import Path

import pytest

from fin.db.conn import connect
from fin.db.rows import remembered_dicts
from fin.db.schema import ensure_database
from fin.db.stack import STACK, use

STATED = (
    "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, scope, "
    "value, reason, actor, status, run_id, stated_at) VALUES ('{0}', 'FY25', 'FY25', 12, "
    "DATE '2025-03-31', 'standalone', {1}, 'r', 'user', 'stated', 'r0', now())"
)


@pytest.fixture
def company(tmp_path: Path) -> Path:
    path = tmp_path / "companies" / "acme.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        for account, value in (("revenue", 500), ("ebitda", 120), ("pat", 40)):
            con.execute(STATED.format(account, value))
    return path


def _temps(con: object) -> set[str]:
    sql = "SELECT table_name FROM duckdb_tables() WHERE temporary"
    return {row[0] for row in con.execute(sql).fetchall()}  # type: ignore[attr-defined]


def _rows(con: object, name: str) -> list[str]:
    return sorted(map(repr, con.execute(f"SELECT * FROM {name}").fetchall()))  # type: ignore[attr-defined]


def test_the_stack_reads_the_views_rows(company: Path) -> None:
    with connect(company) as con:
        plain = {name: _rows(con, name) for name in STACK}
    assert plain["current_facts"]
    sql = (
        "SELECT * FROM metrics, sales_lines, customer_standing, fact_classes, metric_classes, "
        "nwc_year_end, nwc_monthly, register_links"
    )
    for _ in range(2):
        with connect(company) as con:
            use(con, sql)
            assert _temps(con) == set(STACK)
            assert {name: _rows(con, name) for name in STACK} == plain


def test_only_the_views_a_query_reaches_are_made(company: Path) -> None:
    with connect(company) as con:
        use(con, "SELECT * FROM current_facts")
        assert _temps(con) == {"current_facts"}


def test_a_write_connection_reads_the_views(company: Path) -> None:
    with connect(company, write=True) as con:
        use(con, "SELECT * FROM metrics")
        assert _temps(con) == set()


def test_a_write_makes_the_rows_again(company: Path) -> None:
    sql = "SELECT value FROM current_facts WHERE account = 'revenue'"
    with connect(company) as con:
        assert remembered_dicts(con, sql) == [{"value": 500}]
    with connect(company, write=True) as con:
        con.execute("UPDATE stated_figures SET value = 250 WHERE account = 'revenue'")
    with connect(company) as con:
        assert remembered_dicts(con, sql) == [{"value": 250}]
        assert "current_facts" in _temps(con)

"""Query results as plain dicts (column name -> value), ready for JSON."""

from typing import Any

import duckdb

from fin.audit.errors import UnexpectedError
from fin.db import stack
from fin.db.conn import remembered


def fetch_dicts(
    con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Run `sql` with `params` (positional, or named for $name) and return one dict per row."""
    result = con.execute(sql, params or [])
    names = [column[0] for column in result.description or []]
    return [dict(zip(names, row, strict=True)) for row in result.fetchall()]


def remembered_dicts(
    con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """`fetch_dicts`, read once per state of the database file (`remembered`): only for SQL that
    reads the file's tables and views and the constant macros (`display_value`), never a temporary
    view built from files outside the database. For a read of the company views: the views it
    builds on are read from their rows kept for this state (`fin.db.stack`)."""
    key = ("rows", sql, repr(params))

    def compute() -> list[dict[str, Any]]:
        stack.use(con, sql)
        return fetch_dicts(con, sql, params)

    return remembered(con, key, compute)


def insert_rows(con: duckdb.DuckDBPyConnection, table: str, rows: list[tuple[Any, ...]]) -> None:
    """Insert `rows` (tuples of the table's columns, in order) with one statement. DuckDB runs
    `executemany` as one statement per row, so a read that fills a temporary table with a few
    hundred rows spent over a second on it."""
    if not rows:
        return
    marks = "(" + ", ".join("?" for _ in rows[0]) + ")"
    values = ", ".join(marks for _ in rows)
    con.execute(f"INSERT INTO {table} VALUES {values}", [v for row in rows for v in row])  # noqa: S608


def fetch_one(
    con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None
) -> tuple[Any, ...]:
    """The row of `sql` that always gives one (an aggregate, or INSERT ... RETURNING). E012 when
    it gives none: a defect in fin, never read as an empty value."""
    row = con.execute(sql, params or []).fetchone()
    if row is None:
        raise UnexpectedError(f"no row from: {' '.join(sql.split())[:120]}")
    return row

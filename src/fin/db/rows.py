"""Query results as plain dicts (column name -> value), ready for JSON."""

from collections.abc import Sequence
from typing import Any

import duckdb

from fin.audit.errors import UnexpectedError
from fin.db import stack
from fin.db.conn import remembered

CHUNK = 20_000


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


def _column_sql(column: Sequence[Any], sql_type: str, params: list[list[Any]]) -> str:
    """The SELECT item that gives the column's values, its lists (one per Python type) added to
    `params`."""
    parts = []
    for each in {type(v) for v in column if v is not None} or {str}:
        params.append([v if type(v) is each else None for v in column])
        parts.append(f"unnest(${len(params)}::{sql_type}[])")
    return parts[0] if len(parts) == 1 else f"coalesce({', '.join(parts)})"


def insert_rows(
    con: duckdb.DuckDBPyConnection,
    table: str,
    rows: Sequence[Sequence[Any]],
    columns: str | None = None,
) -> None:
    """Insert `rows`, in order, each a value per name of `columns` (names as SQL, comma-separated;
    default: the table's columns), CHUNK rows a statement. Each column is a list parameter of the
    column's type (unnest zips them by position), 25 times faster than a parameter per value; a
    column whose values have several Python types is one list per type, so DuckDB converts each
    value as it would alone and not to the list's common type."""
    if not rows:
        return
    kinds = {row[0]: row[1] for row in con.execute(f"DESCRIBE {table}").fetchall()}
    names = [n.strip().strip('"') for n in columns.split(",")] if columns else list(kinds)
    listed = ", ".join(f'"{name}"' for name in names)
    for start in range(0, len(rows), CHUNK):
        params: list[list[Any]] = []
        columns_of_chunk = zip(*rows[start : start + CHUNK], strict=True)
        selected = [
            _column_sql(column, kinds[name], params)
            for name, column in zip(names, columns_of_chunk, strict=True)
        ]
        con.execute(
            f"INSERT INTO {table} ({listed}) SELECT {', '.join(selected)}",
            params,
        )


def fetch_one(
    con: duckdb.DuckDBPyConnection, sql: str, params: list[Any] | None = None
) -> tuple[Any, ...]:
    """The row of `sql` that always gives one (an aggregate, or INSERT ... RETURNING). E012 when
    it gives none: a defect in fin, never read as an empty value."""
    row = con.execute(sql, params or []).fetchone()
    if row is None:
        raise UnexpectedError(f"no row from: {' '.join(sql.split())[:120]}")
    return row

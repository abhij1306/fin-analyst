"""The company views most readers build on (`current_facts` up to `metrics`, the evidence classes
and the sales lines) and the working capital views the golden eval reads a line at a time, read
once per state of the database file and shared by every read of it.

DuckDB plans a view again in every query that reads it, and inlines it once per reference: on a
small database a query of `ebitda_to_cash` planned and ran the `current_facts` stack about fifteen
times, 0.3 to 0.5 s each query. `use` gives a read-only connection of `fin.db.conn.connect` a TEMP
table of each of these views that a query reaches (through the views and macros it names), named
like the view: DuckDB reads a temporary table before `main` in every query, view and macro, so
every later read on that connection scans rows. The rows are worked out once per `data_version`
of the file (`fin.db.conn.remembered`): the first connection makes them from the views, a later
one fills its TEMP tables from the kept rows. Nothing is written to the file, and a write
connection (which may hold changes not committed yet) reads the views as they are.
"""

from typing import Any

import duckdb

from fin.db.conn import reads_file, remembered, temporary_names
from fin.db.reach import reached, words

STACK = (
    "current_facts",
    "period_figures",
    "metrics_wide",
    "metrics",
    "fact_classes",
    "metric_classes",
    "customer_standing",
    "sales_lines",
    "register_links",
    "nwc_year_end",
    "nwc_monthly",
)
"""In schema order: each is made after the ones it reads."""

Held = tuple[list[tuple[str, str]], list[tuple[Any, ...]]]


def use(con: duckdb.DuckDBPyConnection, sql: str) -> None:
    """Before `sql` runs on `con`: when `con` is a read-only connection of `connect`, give it the
    TEMP table of each view of `STACK` that `sql` reaches and it does not have yet; otherwise
    nothing."""
    if not reads_file(con):
        return
    found = reached(con, words(sql))
    wanted = [name for name in STACK if name in found]
    if not wanted:
        return
    present = temporary_names(con)
    for name in wanted:
        if name not in present:
            _table(con, name)
            present.add(name)


def use_all(con: duckdb.DuckDBPyConnection) -> None:
    """The TEMP table of every view of `STACK`, for a reader about to run many queries on this one
    read-only connection: made from the views, with no copy kept for a later connection."""
    present = temporary_names(con)
    for name in STACK:
        if name not in present:
            con.execute(f"CREATE TEMP TABLE {name} AS SELECT * FROM main.{name}")  # noqa: S608
            present.add(name)


def _table(con: duckdb.DuckDBPyConnection, name: str) -> None:
    made: list[bool] = []
    held = remembered(con, ("stack", name), lambda: _made(con, name, made))
    if not made:
        _filled(con, name, held)


def _made(con: duckdb.DuckDBPyConnection, name: str, made: list[bool]) -> Held:
    con.execute(f"CREATE TEMP TABLE {name} AS SELECT * FROM main.{name}")  # noqa: S608
    columns = [(row[0], row[1]) for row in con.execute(f"DESCRIBE temp.{name}").fetchall()]
    rows = con.execute(f"SELECT * FROM temp.{name}").fetchall()  # noqa: S608
    made.append(True)
    return columns, rows


def _filled(con: duckdb.DuckDBPyConnection, name: str, held: Held) -> None:
    """The TEMP table from the kept rows, each column a list parameter (unnest zips them by
    position): one statement, not one per row or value."""
    columns, rows = held
    values = [list(column) for column in zip(*rows, strict=True)] or [[] for _ in columns]
    listed = ", ".join(
        f'unnest(${i}::{kind}[]) AS "{column}"' for i, (column, kind) in enumerate(columns, 1)
    )
    con.execute(f"CREATE TEMP TABLE {name} AS SELECT {listed}", values)

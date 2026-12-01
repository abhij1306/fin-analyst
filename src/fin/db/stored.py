"""Stored tables (docs/development.md, "Stored tables"): the company views most screens read
first, from `current_facts` up to `metrics` and the sales lines, kept as tables, so a read scans
rows instead of planning a stack of views. Each table `<name>` holds the rows of the view
`<name>_query` of the schema files (`fin.db.schema.stored_tables`, in schema order, each read
by the ones after it).

The macro `fin_stored_sha256` keeps the input tables (every table the views read, from DuckDB's
catalogue) and a fingerprint of those tables, of the stored tables themselves and of the views'
stamp. A write into any of them, by fin or by anything else, a changed view or saved metric, or a
stored table changed or emptied outside fin, changes the fingerprint; a view refresh drops the
macro. Only a writer fills them (`fin.db.conn`): a write connection, when it releases the file
after writes that changed the fingerprint, or when it opens and finds them behind. A reader never
writes: when they are behind (a write outside fin, a command stopped before its fill), it reads
their views instead (`overlay`), as if they were not stored, until the next write of fin.
"""

import hashlib
import json
import re

import duckdb

from fin.db.schema import STAMP, STORED_STAMP, stored_tables

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OBJECTS = """
SELECT table_name FROM duckdb_tables()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
UNION ALL
SELECT view_name FROM duckdb_views()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
"""
_TABLES = """
SELECT table_name FROM duckdb_tables()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
"""
_BODIES = """
SELECT view_name, sql FROM duckdb_views()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
UNION ALL
SELECT function_name, macro_definition FROM duckdb_functions()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
    AND function_type IN ('macro', 'table_macro')
"""


def state(con: duckdb.DuckDBPyConnection) -> str:
    """'current' when the stored tables hold what their views give now (their fingerprint is the
    one kept when they were last filled), 'stale' when they must be filled again, and 'absent'
    when a stored table, its view or an input table is missing (a database without the schema, or
    one changed outside fin: the view refresh brings a view back, a missing table is E002,
    `fin.db.schema`)."""
    names = stored_tables("company")
    wanted = {*names, *(f"{name}_query" for name in names)}
    found = {row[0] for row in con.execute(_OBJECTS).fetchall()}
    if not wanted <= found:
        return "absent"
    try:
        [(kept,)] = con.execute(f"SELECT {STORED_STAMP}()").fetchall()
    except duckdb.CatalogException:
        return "stale"
    inputs, digest = json.loads(kept)
    try:
        now = _digest(con, inputs)
    except duckdb.CatalogException:
        return "absent"
    return "current" if digest == now else "stale"


def fill(con: duckdb.DuckDBPyConnection) -> None:
    """Fill the stored tables again from their views on the write connection `con`, and keep
    their fingerprint, in one transaction."""
    names = stored_tables("company")
    con.execute("BEGIN TRANSACTION")
    try:
        for name in names:
            con.execute(f"DELETE FROM {name}")  # noqa: S608
            con.execute(f"INSERT INTO {name} SELECT * FROM {name}_query")  # noqa: S608
        inputs = _inputs(con, names)
        kept = json.dumps([inputs, _digest(con, inputs)])
        con.execute(f"CREATE OR REPLACE MACRO {STORED_STAMP}() AS '{kept}'")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def overlay(con: duckdb.DuckDBPyConnection) -> None:
    """On the read connection `con` only: each stored table read as its view, through a TEMP view
    of the same name (it comes before the table in every query, view and macro); nothing is
    written to the file."""
    for name in stored_tables("company"):
        con.execute(f"CREATE OR REPLACE TEMP VIEW {name} AS SELECT * FROM main.{name}_query")  # noqa: S608


def _digest(con: duckdb.DuckDBPyConnection, inputs: list[str]) -> str:
    """The fingerprint: each input and stored table's row count and sum of row hashes, and the
    views' stamp."""
    tables = [*inputs, *stored_tables("company")]
    each = "SELECT '{0}', count(*), sum(hash(x)) FROM {0} AS x"
    sql = " UNION ALL ".join(each.format(t) for t in tables)
    rows = con.execute(sql).fetchall()
    [(views,)] = con.execute(f"SELECT {STAMP}()").fetchall()
    text = json.dumps([views, rows], default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _inputs(con: duckdb.DuckDBPyConnection, names: tuple[str, ...]) -> list[str]:
    """The tables, other than the stored ones, that the views `<name>_query` read, through every
    view and macro they use."""
    tables = {row[0] for row in con.execute(_TABLES).fetchall()}
    bodies: dict[str, str] = {}
    for name, body in con.execute(_BODIES).fetchall():
        bodies[name] = f"{bodies.get(name, '')} {body or ''}"
    found: set[str] = set()
    seen: set[str] = set()
    todo = [f"{name}_query" for name in names]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        if name in bodies:
            words = {w.lower() for w in _NAME.findall(bodies[name])}
            todo += [w for w in words if w in bodies or w in tables]
        elif name in tables:
            found.add(name)
    return sorted(found - set(names))

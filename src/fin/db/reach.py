"""What a query reaches in a database: the views and macros it names, the ones they name, and so
on down to the tables. Read from DuckDB's catalogue once per state of the file
(`fin.db.conn.remembered`), by the words of each body: a word that names a view, macro or table
counts, so a column named like a table only makes the set larger, never smaller."""

import re

import duckdb

from fin.db.conn import remembered

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BODIES = """
SELECT view_name, sql FROM duckdb_views()
WHERE NOT internal AND NOT temporary AND database_name = current_database()
UNION ALL
SELECT function_name, macro_definition FROM duckdb_functions()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
    AND function_type IN ('macro', 'table_macro')
"""
_TABLES = """
SELECT table_name FROM duckdb_tables()
WHERE NOT internal AND NOT temporary AND database_name = current_database() AND schema_name = 'main'
"""


def words(text: str) -> set[str]:
    """The identifiers of `text`, lower case."""
    return {word.lower() for word in _NAME.findall(text)}


def reached(con: duckdb.DuckDBPyConnection, names: set[str]) -> set[str]:
    """Every name that `names` reach through the bodies of the views and macros they name."""
    bodies = remembered(con, ("reach bodies",), lambda: _bodies(con))
    return _reached(names, bodies)


def _reached(names: set[str], bodies: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    todo = list(names)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo += bodies.get(name, ())
    return seen


def tables(con: duckdb.DuckDBPyConnection, names: frozenset[str]) -> list[str]:
    """The tables of the file that `names` reach, sorted."""
    found = remembered(con, ("reach tables",), lambda: _tables(con))
    return remembered(con, ("reach", names), lambda: sorted(reached(con, set(names)) & found))


def _bodies(con: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    """The names of views, macros and tables in each view's and macro's body."""
    bodies: dict[str, set[str]] = {}
    for name, body in con.execute(_BODIES).fetchall():
        bodies.setdefault(name.lower(), set()).update(words(body or ""))
    known = set(bodies) | _tables(con)
    return {name: found & known for name, found in bodies.items()}


def _tables(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {row[0].lower() for row in con.execute(_TABLES).fetchall()}

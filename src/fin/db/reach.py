"""What a query reaches in a database: the views and macros it names, the ones they name, and so
on down to the tables. Read from DuckDB's catalogue by the words of each body: a word that names a
view, macro or table counts, so a column named like a table only makes the set larger, never
smaller. The catalogue is read once per schema stamp (`fin.db.schema.STAMP`, which fin writes with
every change to a view, a macro or the schema files), not once per write of the data."""

import re

import duckdb

from fin.db.conn import remembered
from fin.db.schema import STAMP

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
    return _reached(names, _catalogue(con)[0])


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
    found = _catalogue(con)[1]
    return remembered(con, ("reach", names), lambda: sorted(reached(con, set(names)) & found))


Catalogue = tuple[dict[str, set[str]], set[str]]
_by_stamp: dict[str, Catalogue] = {}


def _catalogue(con: duckdb.DuckDBPyConnection) -> Catalogue:
    """The names in each view's and macro's body, and the tables: kept per schema stamp, read
    again for a file that has none."""
    stamp = remembered(con, ("reach stamp",), lambda: _stamp(con))
    if stamp is None:
        return _read(con)
    found = _by_stamp.get(stamp)
    if found is None:
        found = _by_stamp[stamp] = _read(con)
    return found


def _stamp(con: duckdb.DuckDBPyConnection) -> str | None:
    try:
        [(found,)] = con.execute(f"SELECT {STAMP}()").fetchall()
    except duckdb.CatalogException:
        return None
    return str(found)


def _read(con: duckdb.DuckDBPyConnection) -> Catalogue:
    bodies: dict[str, set[str]] = {}
    for name, body in con.execute(_BODIES).fetchall():
        bodies.setdefault(name.lower(), set()).update(words(body or ""))
    tables = _tables(con)
    known = set(bodies) | tables
    return {name: found & known for name, found in bodies.items()}, tables


def _tables(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {row[0].lower() for row in con.execute(_TABLES).fetchall()}

"""What a query reaches in a database: the views and macros it names, the ones they name, and so
on. Read from DuckDB's catalogue by the words of each body: a word that names a
view or macro counts, so a column named like a view only makes the set larger, never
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


def words(text: str) -> set[str]:
    """The identifiers of `text`, lower case."""
    return {word.lower() for word in _NAME.findall(text)}


def reached(con: duckdb.DuckDBPyConnection, names: set[str]) -> set[str]:
    """`names` and every view and macro they reach through the bodies of the ones they name."""
    bodies = _catalogue(con)
    seen: set[str] = set()
    todo = list(names)
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        todo += bodies.get(name, ())
    return seen


_by_stamp: dict[str, dict[str, set[str]]] = {}


def _catalogue(con: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    """The names of views and macros in each view's and macro's body: kept per schema stamp, read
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


def _read(con: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    bodies: dict[str, set[str]] = {}
    for name, body in con.execute(_BODIES).fetchall():
        bodies.setdefault(name.lower(), set()).update(words(body or ""))
    return {name: found & set(bodies) for name, found in bodies.items()}

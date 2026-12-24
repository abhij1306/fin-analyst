"""`fin schema <co> --table plain[.<start of a name>]`: the plain tables (files stored as they are)
with their columns, tables with the same columns together. For `plain.<name>` each column also has
its type and its first value, so a query can be written without reading the table first."""

from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.output.listed import brief
from fin.output.table import cell

PREFIX = "plain."
TOTALS = (
    "every table has source_row (its row in the file); a Total row at the foot is left out, any "
    "other total or subtotal is kept as a row: leave it out of a sum"
)
_TABLES = """
SELECT t.table_name, s.row_count, f.file_name, s.sheet,
    (SELECT list({'name': c.column_name, 'type': c.data_type, 'reserved': c.column_name IN (
        SELECT keyword_name FROM duckdb_keywords() WHERE keyword_category = 'reserved')}
        ORDER BY c.ordinal_position)
     FROM information_schema.columns c
     WHERE c.table_schema = 'plain' AND c.table_name = t.table_name
         AND c.column_name <> 'source_row') AS columns
FROM information_schema.tables t
JOIN table_sheets s USING (table_name)
JOIN table_files f USING (file_id)
WHERE t.table_schema = 'plain' AND starts_with(t.table_name, ?)
ORDER BY t.table_name
"""


def asked(name: str) -> bool:
    return name == "plain" or name.startswith(PREFIX)


def describe_plain(con: duckdb.DuckDBPyConnection, name: str) -> list[dict[str, Any]]:
    """The plain tables whose name starts as asked: table, rows, file, sheet and columns; with a
    name after `plain.`, each column's first value as a sample."""
    start = name.removeprefix("plain").removeprefix(".")
    tables = fetch_dicts(con, _TABLES, [start])
    for table in tables if start else []:
        names = [_quoted(column["name"]) for column in table["columns"]]
        firsts = ", ".join(f"first({name}) FILTER ({name} IS NOT NULL)" for name in names)
        source = _quoted(table["table_name"])
        values = con.execute(f"SELECT {firsts} FROM plain.{source}").fetchall()[0]  # noqa: S608
        for column, value in zip(table["columns"], values, strict=True):
            column["sample"] = value
    return tables


def _quoted(name: str) -> str:
    escaped = name.replace('"', '""')
    return f'"{escaped}"'


def _column(column: dict[str, Any]) -> str:
    name = _quoted(column["name"]) if column["reserved"] else column["name"]
    if "sample" not in column:
        return name
    return f"{name} {column['type']} ({cell(column['sample']) or 'no value'})"


def format_plain(tables: list[dict[str, Any]]) -> str:
    """A line per set of columns: its tables with their rows, then the columns. A table with
    samples has its own line."""
    alike: dict[str, list[dict[str, Any]]] = {}
    for table in tables:
        columns = table["columns"]
        own = [table["table_name"]] if any("sample" in c for c in columns) else []
        alike.setdefault(", ".join([*own, *(c["name"] for c in columns)]), []).append(table)
    lines = [
        f"{', '.join(f'{t["table_name"]} ({t["row_count"]})' for t in same)}: "
        + ", ".join(map(_column, same[-1]["columns"]))
        for same in alike.values()
    ]
    head = "plain tables (rows) and their columns; " + TOTALS
    rest = "`--table plain.<start of a name>` lists the ones you name"
    return "\n".join([head, *brief(lines, rest)]) if lines else "no plain tables of that name"

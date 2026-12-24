"""Bringing the tables of an existing database up to the schema files (owner, 2026-12-23: from
release 2.1.0 on, an update keeps the loaded deals). The files are the only description of a
database: `behind` compares it with an empty one made from them, `add` creates the missing tables
and adds the missing columns (nullable, or with their default), and no longer requires a column the
files dropped or let be empty (its values stay). A table whose CHECK rules differ is made again
with its rows (`rebuild`: DuckDB cannot change a CHECK). What cannot be done that way is
left as it is and said in plain words (`Behind.manual`)."""

from dataclasses import dataclass, field
from typing import NamedTuple

import duckdb


class Column(NamedTuple):
    type: str
    default: str | None
    required: bool


@dataclass(frozen=True)
class Tables:
    """The tables of a database: their columns, and the rules a row must pass (CHECK, UNIQUE and
    PRIMARY KEY) as DuckDB writes them."""

    columns: dict[str, dict[str, Column]]
    rules: dict[str, set[str]]


@dataclass(frozen=True)
class Behind:
    """What a database lacks: `tables` to create, `columns` (table, column) to add, `loosened`
    columns that may now be empty, what fin cannot change by itself, and `checks`, the tables whose
    CHECK rules are not the files'."""

    tables: list[str]
    columns: list[tuple[str, str]]
    loosened: list[tuple[str, str]]
    manual: list[str]
    checks: list[str] = field(default_factory=list)


def read(con: duckdb.DuckDBPyConnection) -> Tables:
    """The tables of the open database."""
    columns: dict[str, dict[str, Column]] = {}
    for table, name, *rest in con.execute(
        "SELECT c.table_name, c.column_name, c.data_type, c.column_default, NOT c.is_nullable "
        "FROM duckdb_columns() c JOIN duckdb_tables() t USING (database_name, schema_name, "
        "table_name) WHERE database_name = current_database() AND schema_name = 'main' "
        "ORDER BY table_name, column_index"
    ).fetchall():
        columns.setdefault(table, {})[name] = Column(*rest)
    rules: dict[str, set[str]] = {name: set() for name in columns}
    for table, text in con.execute(
        "SELECT table_name, constraint_text FROM duckdb_constraints() WHERE constraint_type "
        "IN ('CHECK', 'UNIQUE', 'PRIMARY KEY') AND database_name = current_database() "
        "AND schema_name = 'main'"
    ).fetchall():
        rules[table].add(text)
    return Tables(columns, rules)


def _new_needs(table: str, have: dict[str, Column], need: dict[str, Column], out: Behind) -> None:
    """Add to `out` the columns a table lacks, and those of another type."""
    for name, column in need.items():
        if name in have:
            if have[name].type != column.type:
                was = f"{have[name].type}, now {column.type}"
                out.manual.append(f"{table}.{name} was {was}")
        elif column.required and column.default is None:
            out.manual.append(f"{table}.{name} is new and every row needs a value")
        else:
            out.columns.append((table, name))


def _old_needs(table: str, have: dict[str, Column], need: dict[str, Column], out: Behind) -> None:
    """Add to `out` the columns a table still requires though fin no longer fills them."""
    for name, column in have.items():
        now = need.get(name)
        if column.required and column.default is None and (now is None or not now.required):
            out.loosened.append((table, name))


def behind(found: Tables, wanted: Tables) -> Behind:
    """What `found` lacks to hold what `wanted` does. A column or a rule only `wanted` has is
    never a problem for the rows of `found`, so an added column goes without its NOT NULL. A table
    with a column fin cannot change keeps its rules when the files only add a CHECK."""
    out = Behind([t for t in wanted.columns if t not in found.columns], [], [], [])
    for table in sorted(wanted.columns.keys() & found.columns.keys()):
        have, need = found.columns[table], wanted.columns[table]
        _new_needs(table, have, need, out)
        _old_needs(table, have, need, out)
        for rule in sorted(found.rules[table] - wanted.rules[table]):
            if not rule.startswith("CHECK"):
                out.manual.append(f"{table} still has the rule {rule}")
            elif table not in out.checks:
                out.checks.append(table)
        added = any(r.startswith("CHECK") for r in wanted.rules[table] - found.rules[table])
        stuck = any(text.startswith(f"{table}.") for text in out.manual)
        if added and not stuck and table not in out.checks:
            out.checks.append(table)
    return out


def add(
    con: duckdb.DuckDBPyConnection, lacks: Behind, wanted: Tables, made: dict[str, str]
) -> None:
    """Create the missing tables from their statements (`made`), add the missing columns and
    drop the NOT NULL of the loosened ones, in the caller's transaction. A row already there
    gets the column's default."""
    for table in lacks.tables:
        con.execute(made[table])
    for table, name in lacks.columns:
        column = wanted.columns[table][name]
        default = "" if column.default is None else f" DEFAULT {column.default}"
        con.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {column.type}{default}')
    for table, name in lacks.loosened:
        con.execute(f'ALTER TABLE "{table}" ALTER COLUMN "{name}" DROP NOT NULL')
    for table in lacks.checks:
        rebuild(con, table, wanted, made[table])


def rebuild(con: duckdb.DuckDBPyConnection, table: str, wanted: Tables, statement: str) -> None:
    """Make the table again from its `statement` with the rows and the columns it has, in the
    caller's transaction: its CHECK rules are then the files'."""
    have = read(con).columns[table]
    con.execute(f'CREATE OR REPLACE TEMP TABLE kept_rows AS FROM "{table}"')
    con.execute(f'DROP TABLE "{table}"')
    con.execute(statement)
    for name, column in have.items():
        if name not in wanted.columns[table]:
            con.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {column.type}')
        elif wanted.columns[table][name].required and not column.required:
            con.execute(f'ALTER TABLE "{table}" ALTER COLUMN "{name}" DROP NOT NULL')
    con.execute(f'INSERT INTO "{table}" BY NAME FROM kept_rows')
    con.execute("DROP TABLE kept_rows")

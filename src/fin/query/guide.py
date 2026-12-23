"""`fin schema`: the views meant for questions, each with its columns and types (read from the
database), one line of meaning and one example query (`VIEW_NOTES`). Also the hint E504 adds
when a query names a column that does not exist: the columns of the tables in the query.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb

from fin.db.conn import connect
from fin.db.schema import in_memory
from fin.paths import company_db_path
from fin.statements import add_view

VIEW_NOTES = {
    "current_facts": {
        "about": (
            "The figures to answer with: one value per account, period and scope, in rupees, "
            "from loaded documents or stated by the user (stated_id)."
        ),
        "example": (
            "SELECT account, period, scope, value, fact_ids FROM current_facts WHERE period = "
            "'FY25' ORDER BY account"
        ),
    },
    "fact_sources": {
        "about": (
            "Each fact with its file, sheet!cell or page, printed label, confirmation and "
            "reader: one join for sources."
        ),
        "example": (
            "SELECT c.account, c.period, c.value, s.source_file, s.source_ref, "
            "s.source_confirmed FROM current_facts c JOIN fact_sources s USING (fact_id)"
        ),
    },
    "standard_statements": {
        "about": (
            "The P&L, balance sheet and cash flow in standard order, with Unmapped / other lines."
        ),
        "example": (
            "SELECT statement, label, value FROM standard_statements WHERE period = 'FY25'"
        ),
    },
    "metrics": {
        "about": (
            "Every metric, built-in and saved, one row per period, scope and metric; value is "
            "a fraction for a ratio; note says what to know about it (annualised, not meaningful "
            "on a negative base, a share of associates in EBITDA)."
        ),
        "example": (
            "SELECT period, scope, metric, value, unit FROM metrics WHERE metric = "
            "'ebitda_margin' ORDER BY period"
        ),
    },
    "metric_inputs": {
        "about": (
            "The facts each metric used, one row per input line; fact_id and stated_id both "
            "NULL means the input is missing, unless nil_under names the printed total a "
            "borrowings or finance cost line is left out of (it counts as 0)."
        ),
        "example": (
            "SELECT metric, account, input_period, fact_id, value FROM metric_inputs WHERE "
            "metric = 'current_ratio' AND period = 'FY25'"
        ),
    },
    "metric_definitions": {
        "about": (
            "What each metric means: category, unit, the periods it is for, its definition and "
            "formula."
        ),
        "example": (
            "SELECT metric, category, unit, definition, formula FROM metric_definitions WHERE "
            "category = 'profitability'"
        ),
    },
    "document_facts": {
        "about": (
            "One value per document, account, period and scope (the lines a document prints "
            "for an account, summed)."
        ),
        "example": (
            "SELECT doc_id, account, period, scope, value, fact_ids FROM document_facts WHERE "
            "account = 'revenue'"
        ),
    },
}
QUESTION_VIEWS = tuple(VIEW_NOTES)

_FROM = re.compile(r"\b(?:from|join|update|into)\s+\"?(\w+)", re.IGNORECASE)
_MISSING = re.compile(r'column (?:named )?"(\w+)"', re.IGNORECASE)


@contextmanager
def _database(root: Path, company: str | None) -> Iterator[duckdb.DuckDBPyConnection]:
    if company is None:
        with in_memory("company") as con:
            add_view(con, root)
            yield con
    else:
        with connect(company_db_path(root, company)) as con:
            add_view(con, root)
            yield con


def _columns(con: duckdb.DuckDBPyConnection, tables: list[str]) -> dict[str, list[tuple[str, str]]]:
    rows = con.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_name IN (SELECT unnest(?)) ORDER BY table_name, ordinal_position",
        [tables],
    ).fetchall()
    found: dict[str, list[tuple[str, str]]] = {}
    for table, column, data_type in rows:
        found.setdefault(table, []).append((column, data_type))
    return found


def describe(
    root: Path, company: str | None = None, table: str | None = None
) -> list[dict[str, Any]]:
    """The question views (or one), in QUESTION_VIEWS order: view, about, example, columns. From
    the company's database, or an empty one made from the schema files."""
    views: list[str] = [table] if table else list(QUESTION_VIEWS)
    with _database(root, company) as con:
        columns = _columns(con, views)
    return [
        {
            "view": view,
            "about": VIEW_NOTES[view]["about"],
            "example": VIEW_NOTES[view]["example"],
            "columns": [{"name": name, "type": kind} for name, kind in columns[view]],
        }
        for view in views
    ]


def format_schema(views: list[dict[str, Any]]) -> str:
    blocks = []
    for view in views:
        columns = ", ".join(f"{c['name']} {c['type']}" for c in view["columns"])
        blocks.append(f"{view['view']}: {view['about']}\n  {columns}\n  e.g. {view['example']}")
    return "\n\n".join(blocks)


def column_hint(con: duckdb.DuckDBPyConnection, sql: str, cause: str, company: str) -> str:
    """For an error naming a column: the columns of the tables in `sql`, the question views that
    have that column, and a pointer to `fin schema`. Empty for any other error."""
    missing = _MISSING.search(cause)
    if missing is None:
        return ""
    named = list(dict.fromkeys(t.lower() for t in _FROM.findall(sql)))
    have = _columns(con, named)
    parts = [f"{t} ({', '.join(c for c, _ in have[t])})" for t in named if t in have]
    hint = f". Columns of the tables in the query: {'; '.join(parts)}" if parts else ""
    column = missing[1].lower()
    holders = [
        t for t, cols in _columns(con, list(QUESTION_VIEWS)).items()
        if t not in named and any(c == column for c, _ in cols)
    ]  # fmt: skip
    if holders:
        hint += f". {column} is a column of {', '.join(sorted(holders))}"
    return f"{hint}. `uv run fin schema {company}` lists the views for questions and their columns"

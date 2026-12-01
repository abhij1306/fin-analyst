"""Reading and showing the analysis tables of `fin.diligence.analysis_tables.ANALYSES`: the one
reader every output calls (`fin analytics`, the reports, the databook, the Analyses screen), and the
cell text they share. Python only formats: every figure, share and total is SQL. A missing figure
is "n/a", never 0. Each table names its basis and every playbook rule it read, with its value and
source; each row carries its evidence class.
"""

import re
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.config import Display
from fin.db.rows import remembered_dicts
from fin.diligence import halves
from fin.diligence.analysis_tables import ANALYSES, BY_NAME, MONTHS, Analysis
from fin.display import add_macro, sql_params
from fin.playbook import values

MISSING = "n/a"
NAMED = re.compile(r"\$([a-z_]+)")


def _rows(con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """The query's rows, given only the named parameters it uses."""
    used = {name: params[name] for name in sorted(set(NAMED.findall(sql)))}
    return remembered_dicts(con, sql, used)


def _holds(con: duckdb.DuckDBPyConnection, sql: str) -> bool:
    """Whether the condition query returns true."""
    row = con.execute(sql).fetchone()
    return bool(row and row[0])


def applicable(con: duckdb.DuckDBPyConnection, output: str) -> list[str]:
    """The names of the tables `read` gives for `output`, without reading them."""
    if not _holds(con, "SELECT count(*) > 0 FROM engagement"):
        return []
    return [a.name for a in ANALYSES if output in a.outputs and (not a.when or _holds(con, a.when))]


def read(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    output: str,
    display: Display | None = None,
    names: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Every table marked for `output` (only those of `names` when given), in list order: {name,
    title, basis, rules, rows}. Money is rupees, or the display unit (converted in SQL) when
    `display` is given; none when the company has no engagement, as every table is of the latest
    one. E712 when the database holds no value for a rule a table reads."""
    if not _holds(con, "SELECT count(*) > 0 FROM engagement"):
        return []
    chosen = [a for a in ANALYSES if output in a.outputs and (names is None or a.name in names)]
    params: dict[str, Any] = {}
    if display is not None:
        add_macro(con)
        params = sql_params(display)
    rules: dict[str, str] = {}
    if any(MONTHS in a.source for a in chosen):
        timing = halves.timing(con, root, company)
        params["months"] = halves.recognised_months(con, timing)
        rules["revenue_timing"] = timing.text
    out = []
    for a in chosen:
        if a.when and not _holds(con, a.when):
            continue
        for rule in a.rules:
            rules.setdefault(rule, values.note(values.read(con, rule)))
        out.append({
            "name": a.name,
            "title": a.title,
            "basis": a.basis,
            "rules": [rules[rule] for rule in a.rules],
            "rows": _rows(con, a.select(display is not None), params),
        })  # fmt: skip
    return out


def rule_lines(tables: list[dict[str, Any]]) -> list[str]:
    """Every rule the tables read, once, in order."""
    return list(dict.fromkeys(rule for t in tables for rule in t["rules"]))


def heading(column: str) -> str:
    return column.replace("_", " ").capitalize()


def ratio(value: Decimal) -> str:
    return f"{(Decimal(value) * 100).quantize(Decimal('0.1'), ROUND_HALF_UP)}%"


def cell(analysis: Analysis, column: str, value: Any, money: Callable[[Decimal], str]) -> str:
    """One cell as text: money through `money`, a fraction as a percentage, a coded value in
    words, a missing value as n/a."""
    if value is None:
        return MISSING
    if column in analysis.money:
        return money(value)
    if column in analysis.ratios:
        return ratio(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    words = dict(analysis.labels).get(column)
    return words.get(value, str(value)) if words else str(value)


def shown(
    table: dict[str, Any], money: Callable[[Decimal], str]
) -> tuple[list[str], list[list[str]]]:
    """A table's headings and rows as text."""
    analysis = BY_NAME[table["name"]]
    heads = analysis.heads
    rows = [[cell(analysis, c, row[c], money) for c in heads] for row in table["rows"]]
    return [heading(c) for c in heads], rows


def caption(table: dict[str, Any]) -> str:
    """The table's basis and the rules it read, as one sentence."""
    rules = f" Rules: {'; '.join(table['rules'])}." if table["rules"] else ""
    return f"Basis: {table['basis']}.{rules}"


def text_lines(tables: list[dict[str, Any]], money: Callable[[Decimal], str]) -> list[str]:
    """Plain text for `fin analytics`: each table's title, basis and rules, then its rows."""
    out: list[str] = []
    for table in tables:
        heads, rows = shown(table, money)
        out += [f"{table['title']}: {caption(table)}", "  " + " | ".join(heads)]
        out += ["  " + " | ".join(row) for row in rows] or ["  no rows"]
    return out

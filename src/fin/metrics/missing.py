"""Why a metric has no value: the inputs it lacks, and what the user can do about each.

A metric with a missing input is NULL (never zero; company_views.sql). `not_computed` turns that
into a sentence: "EBITDA not computed for FY24 standalone: no finance_cost for FY24. Load a document
that has it, or state it (...)". An input is missing when `metric_inputs` has neither a document
line (fact_id) nor a figure the user stated (stated_id) for it, and is not a nil line (`nil_under`:
a borrowings or finance cost line left out under a printed total of a fully mapped statement
counts as 0); the sentence counts the lines not mapped yet. A ratio on a zero or negative base
says so (the metric's `note`). The `fin engagement bridge` text
and `fin audit <co> <metric> <period>` print it. A metric that compares years of different
lengths (growth, CAGR, TTM and `[year-1]` compare only years of equal months, `fin.periods`) says
so instead: "Revenue growth not computed for FY25 standalone: not comparable: FY24 is 15 months,
FY25 12 months".
"""

from typing import Any

import duckdb

from fin.db.rows import fetch_dicts

_MISSING_SQL = """
SELECT d.label, i.account, i.input_period
FROM metrics m
JOIN metric_definitions d USING (metric)
LEFT JOIN metric_inputs i ON i.metric = m.metric AND i.period = m.period AND i.scope = m.scope
    AND i.fact_id IS NULL AND i.stated_id IS NULL AND i.nil_under IS NULL
WHERE m.value IS NULL AND m.metric = ? AND m.period = ? AND m.scope = ?
ORDER BY i.input_period DESC, i.account
"""


_NOTE_SQL = "SELECT note FROM metrics WHERE metric = ? AND period = ? AND scope = ?"

_UNMAPPED_SQL = """
SELECT period, statement, lines FROM unmapped_lines
WHERE scope = ? AND list_contains(?, period) ORDER BY period, statement
"""

_OTHER_LENGTH = """
SELECT y.period, y.months, z.period, z.months
FROM fiscal_periods x
JOIN fiscal_periods z ON z.period = x.fiscal_year
JOIN fiscal_periods y ON y.kind = 'year' AND y.ordinal BETWEEN z.ordinal - 5 AND z.ordinal - 1
WHERE x.period = ? AND y.months <> z.months
ORDER BY y.ordinal DESC
"""


def missing_inputs(
    con: duckdb.DuckDBPyConnection, metric: str, period: str, scope: str
) -> tuple[str, list[tuple[str, str]]] | None:
    """(label, [(account, input period)]) when the metric exists for the period and scope with
    no value, else None. An empty list: no input is missing (a denominator is zero or negative)."""
    rows = fetch_dicts(con, _MISSING_SQL, [metric, period, scope])
    if not rows:
        return None
    pairs = [(r["account"], r["input_period"]) for r in rows if r["account"] is not None]
    return rows[0]["label"], list(dict.fromkeys(pairs))


def not_computed(
    con: duckdb.DuckDBPyConnection, company: str, metric: str, period: str, scope: str
) -> str | None:
    """The sentence saying why the metric is not computed, or None when it has a value (or no
    row for the period and scope)."""
    found = missing_inputs(con, metric, period, scope)
    if found is None:
        return None
    label, pairs = found
    head = f"{label} not computed for {period} {scope}"
    if not pairs:
        [(note,)] = con.execute(_NOTE_SQL, [metric, period, scope]).fetchall()
        return f"{head}: {note or 'a denominator is zero or negative'}"
    if any(when is None for _, when in pairs):
        other = con.execute(_OTHER_LENGTH, [period]).fetchall()
        if other:
            (earlier, months, year, own), *_ = other
            return f"{head}: not comparable: {earlier} is {months} months, {year} {own} months"
    lacks = ", ".join(f"no {account} for {when}" for account, when in pairs)
    account, when = pairs[0]
    unmapped = con.execute(_UNMAPPED_SQL, [scope, [when for _, when in pairs]]).fetchall()
    waiting = "".join(
        f". {lines} {statement.replace('_', ' ')} line{'' if lines == 1 else 's'} of {when} not "
        f"mapped yet (`fin review list {company}`)"
        for when, statement, lines in unmapped
    )
    return (
        f"{head}: {lacks}{waiting}. Load a document that has it, or state it "
        f"(`fin fact state {company} --account {account} --period {when} --scope {scope} --value 0 "
        "--reason ...` for a nil)"
    )


def not_computed_rows(
    con: duckdb.DuckDBPyConnection, company: str, metric: str, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """For each row (period, scope), the sentence when the metric is not computed there."""
    out = []
    for row in rows:
        message = not_computed(con, company, metric, row["period"], row["scope"])
        if message is not None:
            out.append({"metric": metric, "period": row["period"], "scope": row["scope"],
                        "message": message})  # fmt: skip
    return out

"""What the report shows from the financial statements, read with SQL, and the data hash.

`collect` reads one company and scope (and, for the summary, the company's other scope):
- metrics (the `metrics` view) for every period, and every current fact with its unit and the cell
  or page of each line behind it (a value summed from several lines lists them all);
- the appendix facts: those behind the metrics of the periods the tables show (both scopes),
  through `metric_inputs`, plus the facts the tables show themselves (the key facts and the
  condensed statements' subtotals), and those behind the narrative's references (a fact, or a
  metric's inputs, of any period);
- the standard statements (`fin.statements`), condensed to the printed subtotals, for the appendix;
- metric definitions (`metric_definitions`) for the metrics the report shows;
- findings open or accepted (`fin.findings`): accepted ones are in the figures as filed; a held
  document (with open findings) is not;
- data coverage: mapped share per statement (`statement_coverage`), statement pages fin could not
  read (`documents.unread_pages`), unconfirmed mappings, and missing data: the NULL metrics the
  report shows, with their scope and missing inputs (`_wanted`: every metric of the years shown,
  the quarter table's of the quarters shown, the other scope's summary table, and the narrative's
  metric references); the figures the user stated (`stated_now`, fin.facts) with their reasons;
  and the figures corrected with `fin fact correct` (`corrected_now`) with theirs;
- peers (optional): the key metrics of other companies for the latest fiscal year all have.

`data_hash` is the SHA-256 of all of it as sorted JSON, so the same data always gives the same hash.
Ratios, growth and days are computed in SQL; `fin.report.tables` only formats them for display.
"""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import duckdb

from fin.audit.errors import ReportRenderFailed
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.map.dictionary import load_accounts
from fin.paths import company_db_path
from fin.playbook import values
from fin.report import sections
from fin.statements import STATEMENTS, statement_rows

REPORT_RULES = (
    "report_years",
    "report_quarters",
    "report_key_metrics",
    "report_quarter_metrics",
    "day_count",
    "ebitda_excludes",
)
Rows = list[tuple[str, str]]

WALK_ACCOUNTS = ("cf_op_profit_before_wc", "cf_cash_generated", "cf_taxes_paid", "cf_capex")
LEADING = ("ebitda", "revenue", "cfo", "free_cash_flow")

_METRICS_SQL = """
SELECT m.metric, m.period, m.period_months, m.value, m.note
FROM metrics m WHERE m.scope = ?
ORDER BY m.metric, m.period_end, m.period_months DESC
"""

_PERIODS_SQL = """
SELECT DISTINCT m.period, m.period_months, m.period_end, p.kind
FROM metrics m LEFT JOIN fiscal_periods p ON p.period = m.period WHERE m.scope = ?
ORDER BY m.period_end, m.period_months DESC
"""

FACT_SOURCES = """
SELECT cf.scope, cf.account, cf.period, cf.period_months, cf.period_end, cf.value, cf.fact_ids,
       d.file_name,
       CASE WHEN len(cf.fact_ids) > 1 THEN 'sum of ' || len(cf.fact_ids) || ': ' ELSE '' END
       || string_agg(source_ref(r.sheet, r.cell, r.page)
                     || coalesce(', corrected #' || c.correction_id, ''), '; ' ORDER BY f.fact_id)
           AS source_ref
FROM (SELECT *, unnest(fact_ids) AS line_id FROM current_facts) cf
JOIN facts f ON f.fact_id = cf.line_id
JOIN raw_values r ON r.raw_id = f.raw_id
JOIN documents d ON d.doc_id = cf.doc_id
LEFT JOIN corrected_now c ON c.fact_id = f.fact_id
GROUP BY cf.scope, cf.account, cf.period, cf.period_months, cf.period_end, cf.value, cf.fact_ids,
         d.file_name
UNION ALL
SELECT cf.scope, cf.account, cf.period, cf.period_months, cf.period_end, cf.value, cf.fact_ids,
       'stated by the user', 'stated #' || cf.stated_id || ', reason under Figures the user stated'
FROM current_facts cf
WHERE cf.stated_id IS NOT NULL
"""
_FACTS_SQL = f"""
SELECT * FROM ({FACT_SOURCES}) WHERE scope = ? ORDER BY account, period_end, period_months DESC
"""

_HAS_YEARS_SQL = """
SELECT count(*) > 0 FROM metrics m JOIN fiscal_periods p USING (period)
WHERE m.scope = ? AND p.kind = 'year'
"""

_SCOPES_SQL = "SELECT DISTINCT scope FROM metrics ORDER BY scope"

_DEFINITIONS_SQL = """
SELECT metric, label, times, category, unit, definition, formula,
    metric IN (SELECT metric FROM saved_metrics WHERE status = 'confirmed') AS saved,
    (
        SELECT string_agg(DISTINCT f.unit_of_measure, ' / ' ORDER BY f.unit_of_measure)
        FROM saved_metric_operands o JOIN operating_figures f ON f.measure = o.operand
        WHERE o.metric = d.metric AND o.kind = 'measure'
    ) AS unit_of_measure
FROM metric_definitions d
ORDER BY position
"""

_USED_SQL = """
SELECT DISTINCT scope, account, input_period FROM metric_inputs
WHERE (fact_id IS NOT NULL OR stated_id IS NOT NULL) AND (list_contains(?, scope || ' ' || period)
    OR list_contains(?, scope || ' ' || metric || ' ' || period))
"""

_UNCONFIRMED_SQL = """
SELECT d.file_name, r.raw_label,
       array_to_string(list_sort(list_distinct(list(f.period))), ', ') AS years
FROM facts f
JOIN documents d ON d.doc_id = f.doc_id
JOIN raw_values r ON r.raw_id = f.raw_id
WHERE d.status = 'loaded' AND NOT f.confirmed AND f.scope = ?
GROUP BY d.file_name, r.raw_label
ORDER BY d.file_name, r.raw_label
"""

_MISSING_SQL = """
SELECT m.scope, m.metric, m.period,
       coalesce(nullif(array_to_string(list_sort(list_distinct(
           list(i.account || CASE WHEN i.input_period <> m.period
                                  THEN ' (' || i.input_period || ')' ELSE '' END)
           FILTER (WHERE i.fact_id IS NULL AND i.stated_id IS NULL
               AND i.nil_under IS NULL))), ', '), ''),
           m.note, 'none (a denominator is zero or negative)') AS missing_inputs
FROM metrics m
LEFT JOIN metric_inputs i ON i.metric = m.metric AND i.period = m.period AND i.scope = m.scope
WHERE m.value IS NULL AND list_contains(?, m.scope || ' ' || m.metric || ' ' || m.period)
GROUP BY m.scope, m.metric, m.period, m.period_end, m.period_months, m.note
ORDER BY m.scope <> ?, m.scope, m.period_end, m.period_months DESC, m.metric
"""

FINDINGS_SQL = """
SELECT f.status, coalesce(d.status, 'stated figure') AS document_status, f.file_name,
       coalesce(f.code, f.check_name) AS code,
       f.period, coalesce(f.label, v.account) AS label, coalesce(f.fin_value, v.value) AS fin_value,
       coalesce(f.fin_source, (SELECT string_agg(s.source_ref, ', ' ORDER BY s.fact_id)
           FROM fact_sources s WHERE list_contains(v.fact_ids, s.fact_id))) AS fin_source,
       coalesce(f.other_value, v.other_value) AS other_value,
       coalesce(f.other_source, (SELECT string_agg(s.source_ref, ', ' ORDER BY s.fact_id)
           FROM fact_sources s WHERE list_contains(v.other_fact_ids, s.fact_id))) AS other_source,
       f.other_file
FROM findings f
LEFT JOIN documents d ON d.doc_id = f.doc_id
LEFT JOIN documents o ON o.sha256 = f.other_sha256 AND o.status IN ('loaded', 'held')
    AND f.check_name IN ('cross_document', 'unit_sanity')
LEFT JOIN document_pairs v
    ON v.doc_id = f.doc_id AND v.other_doc_id = o.doc_id AND v.period = f.period
    AND v.scope = f.scope
    AND v.account = coalesce(f.label, v.account)
    AND v.statement = coalesce(f.statement, v.statement)
    AND abs(coalesce(v.difference, v.other_value, v.value))
        > CAST(rule_value('tolerance_cross_document') AS DECIMAL(20, 2))
WHERE f.status IN ('open', 'accepted') AND f.scope = ?
    AND (d.doc_id IS NOT NULL OR f.check_name = 'stated_figure')  -- fin.facts conflicts: no doc_id
ORDER BY f.status, f.file_name, f.period, f.finding_id, v.statement, v.account
"""

_COVERAGE_SQL = """
SELECT statement, figures, mapped, mapped_share
FROM statement_coverage WHERE scope = ?
ORDER BY array_position(?, statement)
"""

_STATED_SQL = """
SELECT stated_id, account, period, value, reason, in_use FROM stated_now WHERE scope = ?
ORDER BY account, period_end, period_months DESC, stated_id
"""

_CORRECTED_SQL = """
SELECT correction_id, account, period, file_name, source, original_value, value, reason
FROM corrected_now
WHERE scope = ? AND doc_id IN (SELECT doc_id FROM documents WHERE status = 'loaded')
ORDER BY account, period, correction_id
"""

_UNREAD_SQL = """
SELECT file_name, unread_pages FROM documents
WHERE status = 'loaded' AND unread_pages IS NOT NULL ORDER BY doc_id
"""


def _scope_data(con: Any, scope: str, units: dict[str, str]) -> dict[str, Any]:
    """Metrics (every period), periods and facts of one scope. Each fact has its account's `unit`
    from `units` (the dictionary's: rupees, or rupees_per_share for EPS)."""
    periods = fetch_dicts(con, _PERIODS_SQL, [scope])
    metrics: dict[str, dict[str, Decimal | None]] = {}
    notes: dict[str, dict[str, str]] = {}
    for row in fetch_dicts(con, _METRICS_SQL, [scope]):
        if row["note"] and row["value"] is not None:
            notes.setdefault(row["metric"], {})[row["period"]] = row["note"]
        metrics.setdefault(row["metric"], {})[row["period"]] = row["value"]
    return {
        "years": [p["period"] for p in periods if p["kind"] == "year"],
        "quarters": [p["period"] for p in periods if p["kind"] == "quarter"],
        "periods": [p["period"] for p in periods],
        "metrics": metrics,
        "notes": notes,
        "facts": [
            row | {"unit": units[row["account"]]} for row in fetch_dicts(con, _FACTS_SQL, [scope])
        ],
    }


def _shown(
    main: dict[str, Any], scope: str, by_scope: dict[str, Any], counts: dict[str, int]
) -> dict[str, list[str]]:
    """The periods the report's tables show, per scope: this scope's latest years and quarters
    (the rules report_years and report_quarters), and the other scope's latest years (its summary
    table)."""
    years = counts["years"]
    shown = {scope: main["years"][-years:] + main["quarters"][-counts["quarters"] :]}
    return shown | {
        s: d["years"][-years:] for s, d in by_scope.items() if s != scope and d["years"]
    }


def report_rules(con: duckdb.DuckDBPyConnection) -> tuple[dict[str, int], list[str]]:
    """How many years and quarters the tables show (the rules report_years and report_quarters)
    and every rule the report used, as named (the day count and EBITDA's through the metrics)."""
    found = {name: values.read(con, name) for name in REPORT_RULES}
    counts = {
        "years": cast(int, found["report_years"].value),
        "quarters": cast(int, found["report_quarters"].value),
    }
    return counts, [values.note(r) for r in found.values()]


def _appendix(
    con: Any,
    scope: str,
    shown: dict[str, list[str]],
    facts: dict[str, list[dict[str, Any]]],
    statements: list[dict[str, Any]],
    references: set[tuple[str, str, str]],
    key_rows: Rows,
) -> list[dict[str, Any]]:
    """The facts behind the shown periods' metrics (their inputs, earlier periods included), the
    facts the tables show themselves (`key_rows` and the condensed `statements` of `scope`), and
    the facts behind the narrative's `references` (kind, name, period), each with its source.
    Those the narrative cites come first, then those behind the key figures, EBITDA and the walk
    to cash, the latest year first."""
    keys = [f"{s} {p}" for s, periods in shown.items() for p in periods]
    cited = _behind(con, [], [f"{scope} {name} {p}" for k, name, p in references if k == "metric"])
    cited |= {(scope, name, p) for kind, name, p in references if kind == "fact"}
    leading = _behind(con, [], [f"{scope} {name} {p}" for name in LEADING for p in shown[scope]])
    leading |= {(scope, name, p) for name in WALK_ACCOUNTS for p in shown[scope]}
    leading |= {
        (s, name, p)
        for s, periods in shown.items()
        for p in periods
        for kind, name in key_rows
        if kind == "fact"
    }
    used = cited | leading | _behind(con, keys, [])
    used |= {(scope, r["account"], r["period"]) for r in statements}
    rows = [row for s in shown for row in facts[s] if (s, row["account"], row["period"]) in used]

    def order(row: dict[str, Any]) -> tuple[bool, bool, bool]:
        key = (row["scope"], row["account"], row["period"])
        return key not in cited, key not in leading, "-" in row["period"]

    rows.sort(key=lambda r: r["period"], reverse=True)
    return sorted(rows, key=order)


def _behind(con: Any, keys: list[str], metric_keys: list[str]) -> set[tuple[str, str, str]]:
    """(scope, account, period) of the facts behind every metric of `keys` (`scope period`) and
    the metrics of `metric_keys` (`scope metric period`)."""
    return {tuple(row) for row in con.execute(_USED_SQL, [keys, metric_keys]).fetchall()}


def _wanted(
    scope: str,
    main: dict[str, Any],
    shown: dict[str, list[str]],
    references: set[tuple[str, str, str]],
    rows: tuple[Rows, list[str]],
) -> list[str]:
    """`scope metric period` of every metric value the report shows: in `scope`, every metric of
    the years shown and the quarter table's of the quarters shown; in the other scope, the summary
    table's; and the narrative's metric references. `rows`: the key rows and the quarter rows."""
    summary = [name for kind, name in rows[0] if kind == "metric"]
    wanted = [
        f"{s} {name} {p}"
        for s, periods in shown.items()
        for p in periods
        for name in (summary if s != scope else main["metrics"] if p in main["years"] else rows[1])
    ]
    return wanted + [f"{scope} {name} {p}" for kind, name, p in references if kind == "metric"]


def _key_values(scope_data: dict[str, Any], years: list[str], key_rows: Rows) -> list[list[Any]]:
    """[kind, name, {year: value}] for the key rows the scope has."""
    out = []
    for kind, name in key_rows:
        if kind == "metric" and name not in scope_data["metrics"]:
            continue
        out.append([kind, name, {year: value_of(scope_data, kind, name, year) for year in years}])
    return out


def _condensed_statements(
    root: Path, company: str, scope: str, years: list[str], subtotals: set[str]
) -> list[Any]:
    """The printed subtotals (`subtotals`: accounts with lines in the dictionary tree) of each
    statement, for `years`, whether or not any line under them is mapped. `complete` is false when
    the mapped lines under it do not add up to the printed figure exactly (`fin statements` then
    shows an "Unmapped / other" line); a subtotal with no mapped line under it is printed as is."""
    rows = statement_rows(root, company, scope=scope)
    return [
        {
            "statement": r["statement"],
            "line_no": r["line_no"],
            "account": r["account"],
            "label": r["label"],
            "period": r["period"],
            "value": r["value"],
            "complete": r["explained"] is None or r["explained"] == r["value"],
        }
        for r in rows
        if r["period"] in years and r["line_type"] == "line" and r["account"] in subtotals
    ]


def _peers(
    root: Path,
    company: str,
    scope: str,
    peers: list[str],
    own: dict[str, Any],
    units: dict[str, str],
    key_rows: Rows,
) -> Any:
    """The key metrics of `company` and each peer for the latest fiscal year all of them have in
    `scope`. Raises E601 for a peer with no database."""
    data = {company: own}
    for peer in peers:
        db = company_db_path(root, peer)
        if not db.is_file():
            raise ReportRenderFailed(f"no database for peer {peer}; ingest its documents first")
        ensure_database(db, "company")
        with connect(db) as con:
            data[peer] = _scope_data(con, scope, units)
    common = set.intersection(*(set(d["years"]) for d in data.values()))
    year = max(common, key=lambda y: own["years"].index(y)) if common else None
    return {
        "year": year,
        "companies": list(data),
        "rows": {
            name: _key_values(d, [year] if year else [], key_rows) for name, d in data.items()
        },
    }


def has_years(con: duckdb.DuckDBPyConnection, scope: str) -> bool:
    """Whether the company has a fiscal year's metrics in `scope`: what `collect` needs."""
    row = con.execute(_HAS_YEARS_SQL, [scope]).fetchone()
    return bool(row and row[0])


def collect(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    scope: str,
    peers: list[str] | None = None,
    references: set[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    """Read everything the report shows on `con`. `references` are the narrative's (kind, name,
    period), for the appendix and the missing data. E601 when the company has no annual metrics in
    `scope`, or a peer has no database."""
    references = references or set()
    accounts = load_accounts(root)
    units = {name: account.unit for name, account in accounts.items()}
    counts, rules = report_rules(con)
    key_rows = sections.key_rows(con, set(accounts))
    quarter_rows = sections.quarter_rows(con)
    own_titles = sections.own_titles(con)
    scopes = [r[0] for r in con.execute(_SCOPES_SQL).fetchall()]
    by_scope = {s: _scope_data(con, s, units) for s in scopes}
    main = by_scope.get(scope) or _scope_data(con, scope, units)
    if not main["years"]:
        raise ReportRenderFailed(
            f"{company} has no annual {scope} data to report on: the report covers "
            "fiscal years (load an annual report, or results with a 'Year ended' column); "
            "quarter and half-year figures are in `fin sql`"
        )
    shown = _shown(main, scope, by_scope, counts)
    years = counts["years"]
    statements = _condensed_statements(
        root,
        company,
        scope,
        main["years"][-years:],
        {a.parent for a in accounts.values() if a.parent},
    )
    facts = {s: d["facts"] for s, d in by_scope.items()}
    appendix = _appendix(con, scope, shown, facts, statements, references, key_rows)
    definitions = fetch_dicts(con, _DEFINITIONS_SQL, [])
    unconfirmed = fetch_dicts(con, _UNCONFIRMED_SQL, [scope])
    wanted = _wanted(scope, main, shown, references, (key_rows, quarter_rows))
    missing = fetch_dicts(con, _MISSING_SQL, [wanted, scope])
    findings = fetch_dicts(con, FINDINGS_SQL, [scope])
    coverage = fetch_dicts(con, _COVERAGE_SQL, [scope, list(STATEMENTS)])
    stated = fetch_dicts(con, _STATED_SQL, [scope])
    corrected = fetch_dicts(con, _CORRECTED_SQL, [scope])
    unread = [
        {"file_name": file_name, **page}
        for file_name, pages in con.execute(_UNREAD_SQL).fetchall()
        for page in json.loads(pages)
    ]
    present = set(main["metrics"])
    shown_definitions = [d for d in definitions if d["metric"] in present]
    section_titles = sections.titles(shown_definitions, own_titles)
    return {
        "company": company,
        "scope": scope,
        **main,
        "shown": counts,
        "rules": rules,
        "key_rows": key_rows,
        "quarter_rows": quarter_rows,
        "fact_units": units,
        "section_titles": section_titles,
        "summary": {
            s: {
                "years": d["years"][-years:],
                "rows": _key_values(d, d["years"][-years:], key_rows),
                "notes": d["notes"],
            }
            for s, d in by_scope.items()
            if d["years"]
        },
        "statements": statements,
        "definitions": sorted(
            shown_definitions, key=lambda d: _section_order(d, list(section_titles))
        ),
        "metric_info": {d["metric"]: d for d in definitions},
        "appendix": appendix,
        "unconfirmed": unconfirmed,
        "missing": missing,
        "findings": findings,
        "coverage": coverage,
        "stated": stated,
        "corrected": corrected,
        "unread": unread,
        "peers": _peers(root, company, scope, peers, main, units, key_rows) if peers else None,
    }


def _section_order(definition: dict[str, Any], keys: list[str]) -> int:
    """Definitions in the order of their sections, then the quarter and headline metrics."""
    key = sections.section_of(definition)
    if key in keys:
        return keys.index(key)
    return len(keys) + sections.ELSEWHERE.index(definition["category"])


def to_json(data: Any) -> str:
    """Sorted JSON with exact decimals and dates as text."""
    return json.dumps(data, sort_keys=True, default=str, ensure_ascii=False, indent=1)


def data_hash(data: dict[str, Any]) -> str:
    return hashlib.sha256(to_json(data).encode("utf-8")).hexdigest()


def fact_row(data: dict[str, Any], account: str, period: str) -> dict[str, Any] | None:
    for row in data["facts"]:
        if row["account"] == account and row["period"] == period:
            return row
    return None


def value_of(data: dict[str, Any], kind: str, name: str, period: str) -> Decimal | None:
    if kind == "fact":
        row = fact_row(data, name, period)
        return None if row is None else row["value"]
    return data["metrics"].get(name, {}).get(period)

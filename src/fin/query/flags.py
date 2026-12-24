"""What `fin sql` says beside its rows, so an answer is not read as more than it is: a raw table
read with rows of files that were replaced or are held, and the findings of the periods in the
result (documents held out of the figures, findings the user accepted)."""

import re
from typing import Any

import duckdb

from fin.db.reach import reached, words
from fin.periods import is_year
from fin.query.guide import QUESTION_VIEWS

SOURCE_CURRENT = {
    "bank_lines": "bank_lines_current",
    "bank_statements": "bank_statements_current",
    "fixed_asset_lines": "fixed_assets_current",
    "gst_returns": "gst_returns_current",
    "gstr2b_lines": "gstr2b_lines_current",
    "ledger_blocks": "ledger_blocks_current",
    "ledger_entries": "ledger_entries_current",
    "orderbook_lines": "orderbook_current",
    "payroll_lines": "payroll_lines_current",
    "register_lines": "register_lines_current",
    "stock_lines": "stock_current",
    "trial_balance": "trial_balance_current",
}
FIGURES = {"facts", "raw_values", "rebuilt_statements", *QUESTION_VIEWS, *SOURCE_CURRENT}
FIGURES |= {*SOURCE_CURRENT.values()}
DOCUMENT_CURRENT = {"facts": "current_facts", "raw_values": "current_facts"}
NOT_CURRENT = """
SELECT DISTINCT s.file_name FROM {table} t JOIN source_files s USING (file_id)
WHERE s.status <> 'loaded' OR s.engagement_id <> (SELECT max(engagement_id) FROM engagement)
ORDER BY 1
"""
DOCUMENTS_NOT_CURRENT = "SELECT file_name FROM documents WHERE status <> 'loaded' ORDER BY doc_id"
HELD = """
SELECT d.doc_id, d.file_name, coalesce(d.basis, 'basis not stated'),
    (SELECT list(DISTINCT f.period) FROM facts f WHERE f.doc_id = d.doc_id),
    (SELECT count(*) FROM findings o WHERE o.doc_id = d.doc_id AND o.status = 'open')
FROM documents d WHERE d.status = 'held' ORDER BY d.doc_id
"""
ACCEPTED = """
SELECT d.doc_id, d.file_name, f.period, count(*),
    (SELECT list(DISTINCT v.period) FROM facts v WHERE v.doc_id = d.doc_id)
FROM findings f JOIN documents d USING (doc_id)
WHERE d.status = 'loaded' AND f.status = 'accepted'
GROUP BY ALL ORDER BY d.doc_id, f.period
"""
PERIOD = re.compile(r"FY\d{2}T?(?:-[A-Z0-9-]+)?")
RANGE = re.compile(r"\bbetween\b|\blike\b|[<>]", re.IGNORECASE)
LOADED_ONLY = re.compile(r"\bstatus\"?\s*(?:=\s*'loaded'|in\s*\(\s*'loaded'\s*\))", re.IGNORECASE)
YEARS_SHOWN = 4


def flags(
    con: duckdb.DuckDBPyConnection, company: str, sql: str, rows: list[dict[str, Any]]
) -> list[str]:
    """The flags of a SELECT that ran, given its rows; none for one that reads no figure. A table
    counts as read when the SQL names it or a view or macro it names reads it; a range of periods
    in the SQL names none."""
    tables = words(sql)
    named = {str(v) for row in rows for v in row.values() if PERIOD.fullmatch(str(v))}
    if named or not RANGE.search(sql):
        named |= set(PERIOD.findall(sql))
    out = _replaced(con, tables, bool(LOADED_ONLY.search(sql)))
    if named or FIGURES & reached(con, tables):
        out += _findings(con, company, named)
    return out


def _replaced(con: duckdb.DuckDBPyConnection, tables: set[str], loaded_only: bool) -> list[str]:
    """A raw table read while some of its rows are not current, unless the SQL joins its files and
    keeps the loaded ones (`loaded_only`): the join alone leaves no row out."""
    out = []
    for table in sorted(tables):
        if table in SOURCE_CURRENT and not (loaded_only and "source_files" in tables):
            found = con.execute(NOT_CURRENT.format(table=table)).fetchall()
            view = SOURCE_CURRENT[table]
        elif table in DOCUMENT_CURRENT and not (loaded_only and "documents" in tables):
            found = con.execute(DOCUMENTS_NOT_CURRENT).fetchall()
            view = DOCUMENT_CURRENT[table]
        else:
            continue
        if found:
            names = ", ".join(name for (name,) in found[:3]) + (", ..." if len(found) > 3 else "")
            out.append(
                f"{table} also holds rows of files that were replaced or are held ({names}), so a "
                f"total counts them too: use {view}"
            )
    return out


def _findings(con: duckdb.DuckDBPyConnection, company: str, named: set[str]) -> list[str]:
    """The held documents with figures for, and the accepted findings of, the periods the query
    names (every period when it names none). A finding with no period (no unit line, a page not
    read) is on every period its document has figures for."""
    see = f"(fin findings list {company})"
    out = []
    for doc_id, name, basis, periods, count in con.execute(HELD).fetchall():
        if covered := {p for p in periods or [] if not named or p in named}:
            out.append(
                f"doc_id {doc_id} ({name}, {basis}) is held, so the current figures "
                f"leave it out: it covers{_of(covered)[3:]}; {count} open findings {see}"
            )
    accepted: dict[str, tuple[int, set[str]]] = {}
    for doc_id, name, period, n, covered in con.execute(ACCEPTED).fetchall():
        periods = {period} if period else set(covered or [])
        if named and not (periods := periods & named):
            continue
        said = f"doc_id {doc_id} ({name}) is used as filed"
        count, on = accepted.get(said, (0, set()))
        accepted[said] = (count + n, on | periods)
    return out + [
        f"{said}: {count} accepted findings{_of(on)} {see}"
        for said, (count, on) in accepted.items()
    ]


def _of(periods: set[str]) -> str:
    years = sorted(periods, key=lambda p: (not is_year(p), p))
    more = f" and {len(years) - YEARS_SHOWN} more" if len(years) > YEARS_SHOWN else ""
    return f" on {', '.join(years[:YEARS_SHOWN])}{more}" if years else ""

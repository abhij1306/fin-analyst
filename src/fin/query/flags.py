"""What `fin sql` says beside its rows, so an answer is not read as more than it is: a raw table
read with rows of files that were replaced or are held, and the findings of the periods in the
result (documents held out of the figures, findings the user accepted)."""

import re
from typing import Any

import duckdb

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
SELECT d.doc_id, d.file_name, f.period, count(*)
FROM findings f JOIN documents d USING (doc_id)
WHERE d.status IN ('held', 'loaded') AND f.status = 'accepted'
GROUP BY ALL ORDER BY d.doc_id, f.period
"""
PERIOD = re.compile(r"FY\d{2}T?(?:-[A-Z0-9-]+)?")
RANGE = re.compile(r"\bbetween\b|\blike\b|[<>]", re.IGNORECASE)


def flags(
    con: duckdb.DuckDBPyConnection, company: str, sql: str, rows: list[dict[str, Any]]
) -> list[str]:
    """The flags of a SELECT that ran, given its rows; none for one that reads no figure. A table
    counts as read when the SQL names it; a range of periods in the SQL names none."""
    tables = set(re.findall(r"\w+", sql.lower()))
    named = {str(v) for row in rows for v in row.values() if PERIOD.fullmatch(str(v))}
    if named or not RANGE.search(sql):
        named |= set(PERIOD.findall(sql))
    out = _replaced(con, tables)
    if named or tables & {*QUESTION_VIEWS, *SOURCE_CURRENT, *SOURCE_CURRENT.values()}:
        out += _findings(con, company, named)
    return out


def _replaced(con: duckdb.DuckDBPyConnection, tables: set[str]) -> list[str]:
    """A raw table read without its files' status, while some of its rows are not current."""
    out = []
    for table in sorted(tables):
        if table in SOURCE_CURRENT and "source_files" not in tables:
            found = con.execute(NOT_CURRENT.format(table=table)).fetchall()
            view = SOURCE_CURRENT[table]
        elif table in DOCUMENT_CURRENT and "documents" not in tables:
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
    names (every period when it names none)."""
    see = f"(fin findings list {company})"
    out = []
    for doc_id, name, basis, periods, count in con.execute(HELD).fetchall():
        if covered := {p for p in periods or [] if not named or p in named}:
            out.append(
                f"doc_id {doc_id} ({name}, {basis}) is held, so the current figures "
                f"leave it out: it covers{_of(covered)[3:]}; {count} open findings {see}"
            )
    accepted: dict[str, tuple[int, set[str]]] = {}
    for doc_id, name, period, n in con.execute(ACCEPTED).fetchall():
        if named and period not in named:
            continue
        said = f"doc_id {doc_id} ({name}) is used as filed"
        count, on = accepted.get(said, (0, set()))
        accepted[said] = (count + n, on | ({period} if period else set()))
    return out + [
        f"{said}: {count} accepted findings{_of(on)} {see}"
        for said, (count, on) in accepted.items()
    ]


def _of(periods: set[str]) -> str:
    years = sorted(periods, key=lambda p: (not is_year(p), p))
    return f" on {', '.join(years[:4])}" if years else ""

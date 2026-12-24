"""`fin schema`: the views meant for questions, each with its columns and types (read from the
database), one line of meaning and, for one view, an example query (`VIEW_NOTES`). Also the hint
E504 adds when a query names a column that does not exist: the columns of the tables in the
query.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb

from fin.db.conn import connect
from fin.db.schema import in_memory
from fin.discrepancies.view import add_view as add_discrepancies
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
    "trial_balance_current": {
        "about": (
            "The trial balance per period, ledger by ledger, from the latest file of each "
            "period; account is the confirmed mapping."
        ),
        "example": (
            "SELECT period, ledger, sum(closing_debit) - sum(closing_credit) AS balance FROM "
            "trial_balance_current WHERE ledger ILIKE '%rent%' GROUP BY ALL ORDER BY period"
        ),
    },
    "ledger_entries_current": {
        "about": "The Ledger Vouchers lines, one row per posting.",
        "example": (
            "SELECT ledger, entry_date, particulars, debit, credit FROM ledger_entries_current "
            "WHERE period = 'FY25' ORDER BY greatest(debit, credit) DESC LIMIT 20"
        ),
    },
    "customer_revenue": {
        "about": (
            "Revenue per customer and period from the sales register; rank and share are over all "
            "of the period's revenue (a non_customer has no rank), segment_share over its segment."
        ),
        "example": (
            "SELECT rank, customer, revenue, share FROM customer_revenue WHERE period = 'FY25' "
            "AND rank <= 10 ORDER BY rank"
        ),
    },
    "customer_concentration": {
        "about": (
            "The share of revenue of the top 1, 5, 10 and 20 customers per period; "
            "group_top1_share and so on with each confirmed customer group as one customer "
            "(empty without one)."
        ),
        "example": (
            "SELECT period, customers, top1_share, top5_share, top10_share FROM "
            "customer_concentration WHERE segment = 'core'"
        ),
    },
    "customer_collections": {
        "about": (
            "What each customer was invoiced, paid (against invoices, and on_account_inr) and owes "
            "at each year end, with overdue ageing; total beside the balance sheet: "
            "receivable_provision."
        ),
        "example": (
            "SELECT customer, open_inr, overdue_over_90_inr FROM customer_collections WHERE "
            "period = 'FY25' ORDER BY open_inr DESC LIMIT 10"
        ),
    },
    "retention_by_basis": {
        "about": "Net and gross revenue retention and customer retention per year.",
        "example": (
            "SELECT period, slice, net_retention, gross_retention, logo_retention FROM "
            "retention_by_basis"
        ),
    },
    "product_revenue": {
        "about": "Revenue per product and period from the sales register.",
        "example": (
            "SELECT product, revenue FROM product_revenue WHERE period = 'FY25' AND segment = "
            "'core' ORDER BY revenue DESC LIMIT 10"
        ),
    },
    "revenue_by_class": {
        "about": (
            "Revenue per confirmed product class (services, resale), recurring or not, with growth."
        ),
        "example": (
            "SELECT period, class, recurring, revenue, share FROM revenue_by_class WHERE "
            "segment = 'core'"
        ),
    },
    "sales_lines": {
        "about": (
            "The sales register line by line, with the period, product class and segment each "
            "line counts in."
        ),
        "example": (
            "SELECT strftime(invoice_date, '%Y-%m') AS month, sum(amount_inr) AS sales FROM "
            "sales_lines WHERE period = 'FY25' GROUP BY 1 ORDER BY 1"
        ),
    },
    "register_lines_current": {
        "about": "The sales and purchase registers as filed (kind 'sales' or 'purchase').",
        "example": (
            "SELECT vendor, sum(amount_inr) AS bought FROM register_lines_current WHERE kind = "
            "'purchase' AND invoice_date BETWEEN '2024-04-01' AND '2025-03-31' GROUP BY 1 ORDER"
            " BY 2 DESC LIMIT 10"
        ),
    },
    "bank_lines_current": {
        "about": "The bank statements line by line.",
        "example": (
            "SELECT txn_date, remarks, debit, credit FROM bank_lines_current ORDER BY "
            "greatest(debit, credit) DESC LIMIT 20"
        ),
    },
    "headcount": {
        "about": "Employees per payroll file and function.",
        "example": "SELECT period, function, employees FROM headcount",
    },
    "top_earners": {
        "about": "The highest paid employees of each payroll file.",
        "example": "SELECT rank, designation, ctc, ctc_share FROM top_earners ORDER BY rank",
    },
    "stub_figures": {
        "about": (
            "The current part-year from its trial balance (unaudited), one row per account: "
            "current_facts and metrics do not have it."
        ),
        "example": "SELECT period, account, value FROM stub_figures WHERE account = 'revenue'",
    },
    "net_debt": {
        "about": "Cash, debt, debt-like items and net debt per year end.",
        "example": "SELECT period, cash, debt, net_debt, unclassified_ledgers FROM net_debt",
    },
    "nwc_year_end": {
        "about": "Net working capital per year end and its parts.",
        "example": (
            "SELECT period, trade_receivables, inventories, trade_payables, net_working_capital"
            " FROM nwc_year_end"
        ),
    },
    "adjusted_ebitda": {
        "about": (
            "Reported and adjusted EBITDA per period, with the investor's and the seller's view."
        ),
        "example": (
            "SELECT period, reported_ebitda, accepted_adjustments, adjusted_ebitda, "
            "proposed_adjustments FROM adjusted_ebitda"
        ),
    },
    "ebitda_bridge": {
        "about": "The steps from reported to adjusted EBITDA.",
        "example": "SELECT period, step, description, amount FROM ebitda_bridge ORDER BY step",
    },
    "related_party_transactions": {
        "about": (
            "Dealings with related parties; empty until disclosures are loaded, which is not "
            "the same as none."
        ),
        "example": "SELECT party, period, nature, amount FROM related_party_transactions",
    },
    "discrepancies": {
        "about": "The differences between two sources that fin reconcile found.",
        "example": (
            "SELECT reconciliation, period, key, left_amount, right_amount, unexplained FROM "
            "discrepancies WHERE over_threshold ORDER BY abs(unexplained) DESC LIMIT 20"
        ),
    },
}
QUESTION_VIEWS = tuple(VIEW_NOTES)
KEYS = ("engagement_id", "file_id", "run_id", "sheet", "row", "class_basis", "provisional_lines")

_FROM = re.compile(r"\b(?:from|join|update|into)\s+\"?(\w+)", re.IGNORECASE)
_MISSING = re.compile(r'column (?:named )?"(\w+)"', re.IGNORECASE)


@contextmanager
def _database(root: Path, company: str | None) -> Iterator[duckdb.DuckDBPyConnection]:
    if company is None:
        with in_memory("company") as con:
            add_view(con, root)
            add_discrepancies(con)
            yield con
    else:
        with connect(company_db_path(root, company)) as con:
            add_view(con, root)
            add_discrepancies(con)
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
    """One view with its column types and an example; several each with their column names only."""
    blocks = []
    for view in views:
        typed = len(views) == 1
        columns = ", ".join(
            f"{c['name']} {c['type']}" if typed else c["name"]
            for c in view["columns"]
            if typed or c["name"] not in KEYS
        )
        example = f"\n  e.g. {view['example']}" if typed else ""
        blocks.append(f"{view['view']}: {view['about']}\n  {columns}{example}")
    more = "" if len(views) == 1 else "\n\n--table <view>: its types and an example query"
    return "\n".join(blocks) + more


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

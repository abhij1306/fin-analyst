"""`fin schema`: the views meant for questions, each with the question it answers, its columns (read
from the database) and, for one view, their types and an example query (`VIEW_NOTES`). Also the
short cause of a failed statement (`cause`), with the views that have the column it missed."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import duckdb
import typer

from fin.db.conn import connect
from fin.db.schema import current_views, in_memory
from fin.discrepancies.view import add_view as add_discrepancies
from fin.paths import company_db_path
from fin.query.plain_guide import describe_plain
from fin.statements import add_view

VIEW_NOTES = {
    "current_facts": {
        "about": (
            "Statement lines (revenue, employee cost, borrowings): one value per account, "
            "period and scope, in rupees."
        ),
        "example": (
            "SELECT account, period, scope, value, fact_ids FROM current_facts WHERE "
            "period = 'FY25' ORDER BY account"
        ),
    },
    "metrics": {
        "about": (
            "Margins, growth, returns, days, cover, net debt/EBITDA; a ratio is a "
            "fraction; note says what to know."
        ),
        "example": (
            "SELECT period, scope, metric, value, unit FROM metrics WHERE metric = "
            "'ebitda_margin' ORDER BY period"
        ),
    },
    "stub_figures": {
        "about": (
            "The part year now running, from its trial balance (unaudited): not in "
            "current_facts or metrics."
        ),
        "example": "SELECT period, account, value FROM stub_figures WHERE account = 'revenue'",
    },
    "standard_statements": {
        "about": (
            "The P&L, balance sheet and cash flow in standard order, with Unmapped / other lines."
        ),
        "example": "SELECT statement, label, value FROM standard_statements WHERE period = 'FY25'",
    },
    "document_differences": {
        "about": (
            "Did a later document change a year (restated, regrouped): each line two "
            "documents give differently by more than the tolerance, once: value is the later "
            "document's, other_value the earlier one's."
        ),
        "example": (
            "SELECT period, account, other_value, value, difference FROM "
            "document_differences ORDER BY abs(difference) DESC"
        ),
    },
    "fact_sources": {
        "about": (
            "Where a statement line comes from: file, sheet!cell or page, printed label, "
            "confirmed, reader."
        ),
        "example": (
            "SELECT c.account, c.period, c.value, s.source_file, s.source_ref, "
            "s.source_confirmed FROM current_facts c JOIN fact_sources s USING (fact_id)"
        ),
    },
    "metric_inputs": {
        "about": (
            "What a metric was computed from; fact_id and stated_id both NULL: the input "
            "is missing (nil_under: counted as 0)."
        ),
        "example": (
            "SELECT metric, account, input_period, fact_id, value FROM metric_inputs WHERE "
            "metric = 'current_ratio' AND period = 'FY25'"
        ),
    },
    "metric_definitions": {
        "about": "What a metric means, and its formula.",
        "example": (
            "SELECT metric, category, unit, definition, formula FROM metric_definitions "
            "WHERE category = 'profitability'"
        ),
    },
    "document_facts": {
        "about": "Every value a document gives, also where another document is used.",
        "example": (
            "SELECT doc_id, account, period, scope, value, fact_ids FROM document_facts "
            "WHERE account = 'revenue'"
        ),
    },
    "adjusted_ebitda": {
        "about": "Reported and adjusted EBITDA, the investor's and the seller's view.",
        "example": (
            "SELECT period, reported_ebitda, accepted_adjustments, adjusted_ebitda, "
            "proposed_investor_adjustments, proposed_seller_adjustments FROM adjusted_ebitda"
        ),
    },
    "ebitda_bridge": {
        "about": "The steps from reported to adjusted EBITDA.",
        "example": "SELECT period, step, description, amount FROM ebitda_bridge ORDER BY step",
    },
    "ebitda_to_cash": {
        "about": "Did EBITDA turn into cash: from EBITDA to operating and free cash flow.",
        "example": (
            "SELECT period, ebitda, working_capital_change, taxes_paid, cfo, capex, "
            "free_cash_flow, cash_conversion FROM ebitda_to_cash"
        ),
    },
    "net_debt": {
        "about": "Cash, debt, debt-like items and net debt per year end.",
        "example": "SELECT period, cash, debt, net_debt, unclassified_ledgers FROM net_debt",
    },
    "nwc_year_end": {
        "about": "Net working capital per year end and its parts.",
        "example": (
            "SELECT period, trade_receivables, inventories, trade_payables, "
            "net_working_capital FROM nwc_year_end"
        ),
    },
    "customer_revenue": {
        "about": (
            "Top customers: revenue, rank and share over all of the period's revenue (a "
            "non_customer has no rank); segment_share is over its segment."
        ),
        "example": (
            "SELECT rank, customer, revenue, share FROM customer_revenue WHERE period = 'FY25' "
            "AND rank <= 10 ORDER BY rank"
        ),
    },
    "customer_concentration": {
        "about": (
            "Concentration: the share of the top 1, 5, 10 and 20 (segment total is all sales; no "
            "total row when every sale is core); "
            "group_top1_share and so on with each confirmed customer group as one customer "
            "(empty without one)."
        ),
        "example": (
            "SELECT period, segment, customers, top1_share, top5_share, top10_share FROM "
            "customer_concentration QUALIFY row_number() OVER (PARTITION BY period ORDER BY "
            "segment = 'total' DESC, segment) = 1"
        ),
    },
    "group_concentration": {
        "about": "The same with confirmed customer groups as one customer.",
        "example": (
            "SELECT period, segment, customers, top1_share, top5_share, top10_share FROM "
            "group_concentration QUALIFY row_number() OVER (PARTITION BY period ORDER BY "
            "segment = 'total' DESC, segment) = 1"
        ),
    },
    "retention_by_basis": {
        "about": (
            "Retention: net, gross and by customer; basis customer, recurring or run_rate "
            "with slice '' is the whole."
        ),
        "example": (
            "SELECT period, basis, net_retention, gross_retention, logo_retention FROM "
            "retention_by_basis WHERE slice = ''"
        ),
    },
    "customer_collections": {
        "about": (
            "What each customer was invoiced, paid (against invoices, and on_account_inr) and owes "
            "at each year end, with overdue ageing; total beside the balance sheet: "
            "receivable_provision."
        ),
        "example": (
            "SELECT customer, open_inr, overdue_over_90_inr FROM customer_collections "
            "WHERE period = 'FY25' ORDER BY open_inr DESC LIMIT 10"
        ),
    },
    "product_revenue": {
        "about": "Revenue per product.",
        "example": (
            "SELECT product, revenue FROM product_revenue WHERE period = 'FY25' AND "
            "segment = 'core' ORDER BY revenue DESC LIMIT 10"
        ),
    },
    "revenue_by_class": {
        "about": "Own services, resale, hardware; recurring share; growth.",
        "example": (
            "SELECT period, class, recurring, revenue, share FROM revenue_by_class WHERE "
            "segment = 'core'"
        ),
    },
    "sales_lines": {
        "about": (
            "Monthly sales, a spike, one customer: the sales register line by line with "
            "its period, class and segment."
        ),
        "example": (
            "SELECT strftime(invoice_date, '%Y-%m') AS month, sum(amount_inr) AS sales "
            "FROM sales_lines WHERE period = 'FY25' GROUP BY 1 ORDER BY 1"
        ),
    },
    "register_lines_current": {
        "about": "Vendors and purchases (kind 'purchase'); both registers as filed.",
        "example": (
            "SELECT vendor, sum(amount_inr) AS bought FROM register_lines_current WHERE "
            "kind = 'purchase' AND invoice_date BETWEEN '2024-04-01' AND '2025-03-31' "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 10"
        ),
    },
    "trial_balance_current": {
        "about": "One ledger or a group of ledgers per period; account is the confirmed mapping.",
        "example": (
            "SELECT period, ledger, sum(closing_debit) - sum(closing_credit) AS balance "
            "FROM trial_balance_current WHERE ledger ILIKE '%rent%' GROUP BY ALL ORDER BY "
            "period"
        ),
    },
    "ledger_entries_current": {
        "about": "Postings, from the Ledger Vouchers.",
        "example": (
            "SELECT ledger, entry_date, particulars, debit, credit FROM "
            "ledger_entries_current WHERE period = 'FY25' ORDER BY greatest(debit, credit) "
            "DESC LIMIT 20"
        ),
    },
    "bank_lines_current": {
        "about": "Payments to or from someone: the bank statements line by line.",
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
        "about": "The highest paid employees.",
        "example": "SELECT rank, designation, ctc, ctc_share FROM top_earners ORDER BY rank",
    },
    "related_party_transactions": {
        "about": (
            "Dealings with related parties; empty until disclosures are loaded, which is "
            "not the same as none."
        ),
        "example": "SELECT party, period, nature, amount FROM related_party_transactions",
    },
    "discrepancies": {
        "about": (
            "Do two sources agree (register, returns, bank or trial balance against the "
            "accounts): every difference fin reconcile found, by level (a comparison has one or "
            "two of them: don't add levels); the summary: `fin discrepancies <co>`."
        ),
        "example": (
            "SELECT reconciliation, period, level, count(*) AS lines, sum(abs(unexplained)) AS "
            "unexplained FROM discrepancies GROUP BY ALL ORDER BY unexplained DESC"
        ),
    },
}
QUESTION_VIEWS = tuple(VIEW_NOTES)
KEYS = {
    "engagement_id", "file_id", "doc_id", "other_doc_id", "run_id", "sheet", "row", "page",
    "class_basis", "provisional_lines", "fiscal_year", "period_months", "period_end",
    "period_start", "period_no", "annual", "choice_id", "corrected_id", "stated_id", "fact_ids",
    "other_fact_ids", "depth", "explained", "coverage", "basis", "class_status", "revenue_class",
    "top1_revenue", "top5_revenue", "top10_revenue", "top20_revenue", "top100_revenue",
    "top300_revenue", "top100_share", "top300_share", "bill_id", "contract_start", "contract_end",
    "term_source", "term_start", "term_end", "handler", "submitted_by", "cf_op_profit_before_wc",
    "cf_cash_generated", "cf_taxes_paid", "from_account", "trial_balance_file", "priced_lines",
    "priced_quantity", "priced_revenue", "engagement_status", "moved_amount",
    "accepted_revenue_effect", "accepted_cost_effect", "accepted_count", "proposed_count",
    "rejected_count", "ebitda_note", "value_id", "row_id", "parent_id", "recon_id", "queryable",
    "threshold", "position", "times", "when_missing", "stands_in_for", "input_fiscal_year",
    "prior_units", "retained_units", "lost_units", "new_units", "snapshot_date", "left_source",
    "right_source", "query_status", "currency_rate", "cell", "provisional", "provisional_revenue",
}  # fmt: skip
"""Columns the map leaves out: `--table <view>` has them."""
NO_NOTE = {"about": "", "example": ""}
MORE = (
    "\n--table <view>: its types and an example; --table plain: the files stored as tables; "
    "`fin analytics <co>`: price and volume, halves, margins and other ready tables"
)

_REPEATED = re.compile(r"\s*\bLINE \d+:.*", re.DOTALL)
_MISSING = re.compile(r'column (?:named )?"(\w+)"', re.IGNORECASE)


@contextmanager
def _database(root: Path, company: str | None) -> Iterator[duckdb.DuckDBPyConnection]:
    if company is None:
        with in_memory("company") as con:
            add_view(con, root)
            add_discrepancies(con)
            yield con
    else:
        path = company_db_path(root, company)
        if path.is_file():
            current_views(path)
        with connect(path) as con:
            add_view(con, root)
            add_discrepancies(con)
            yield con


def _columns(con: duckdb.DuckDBPyConnection, tables: list[str]) -> dict[str, list[tuple[str, str]]]:
    rows = con.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'main' AND table_name IN (SELECT unnest(?)) "
        "ORDER BY table_name, ordinal_position",
        [tables],
    ).fetchall()
    found: dict[str, list[tuple[str, str]]] = {}
    for table, column, data_type in rows:
        found.setdefault(table, []).append((column, data_type))
    return found


def describe(
    root: Path, company: str | None = None, table: str | None = None
) -> list[dict[str, Any]]:
    """The question views in QUESTION_VIEWS order, or one view or table: view, about, example,
    columns (no about or example for one that is not a question view). From the company's database,
    or an empty one made from the schema files. A usage error for a name there is not."""
    with _database(root, company) as con:
        columns = _columns(con, [table] if table else list(QUESTION_VIEWS))
        if table is not None and table not in columns:
            near = get_close_matches(table, _names(con), cutoff=0.4)
            raise typer.BadParameter(f"there is no {table}; the closest: {', '.join(near)}")
    return [
        {
            "view": view,
            "about": VIEW_NOTES.get(view, NO_NOTE)["about"],
            "example": VIEW_NOTES.get(view, NO_NOTE)["example"],
            "columns": [{"name": name, "type": kind} for name, kind in columns[view]],
        }
        for view in ([table] if table else QUESTION_VIEWS)
    ]


def _names(con: duckdb.DuckDBPyConnection) -> list[str]:
    found = con.execute("SELECT DISTINCT table_name FROM information_schema.tables").fetchall()
    return [name for (name,) in found]


def describe_tables(root: Path, company: str, name: str) -> list[dict[str, Any]]:
    """The company's plain tables of that name (`fin.query.plain_guide`)."""
    with _database(root, company) as con:
        return describe_plain(con, name)


def format_schema(views: list[dict[str, Any]]) -> str:
    """The map: each view with the question it answers and its columns. One view alone has its
    column types and an example query too."""
    if len(views) == 1:
        [view] = views
        typed = ", ".join(f"{c['name']} {c['type']}" for c in view["columns"])
        head = f"{view['view']}: {view['about']}" if view["about"] else view["view"]
        return f"{head}\n  {typed}" + (f"\n  e.g. {view['example']}" if view["example"] else "")
    lines = [
        f"{view['view']}: {view['about']}\n  "
        + ", ".join(c["name"] for c in view["columns"] if c["name"] not in KEYS)
        for view in views
    ]
    return "\n".join([*lines, MORE])


def cause(con: duckdb.DuckDBPyConnection, exc: duckdb.Error) -> str:
    """What DuckDB says went wrong, with its closest names and without the statement it repeats;
    for an unknown column, also the question views that have it."""
    said = " ".join(_REPEATED.sub("", str(exc)).split())
    missing = _MISSING.search(said)
    if missing is None:
        return said
    column = missing[1].lower()
    holders = [
        view
        for view, columns in _columns(con, list(QUESTION_VIEWS)).items()
        if any(name == column for name, _ in columns)
    ]
    return f"{said}. {column} is a column of {', '.join(sorted(holders))}" if holders else said

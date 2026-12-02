"""The tables each reconciliation of `fin.reconcile.RECONCILIATIONS` reads, and their fingerprint.

`INPUTS` names, per reconciliation, every table and view its compute and `applies` read, directly
or through the helpers they call (tests/unit/test_reconcile_inputs.py records the statements each
one runs and checks the source text). Its fingerprint is the row count and the sum of row hashes
of every table those names reach through views and macros (`fin.db.reach`), worked out once per
state of the database: a reconciliation computes the same lines from the same rows and the same
engagement, so `fin.reconcile.now` and `applies` keep their result while it is unchanged, across
writes to any other table (a stated figure, a gate approval, a mapping it does not read).

`RULE_INPUTS` names the playbook rules each one reads (every run is hashed with the query
threshold): the fingerprint takes those rows of `rule_values` only, so a changed credit term works
bank_vs_invoices out again while a rule no reconciliation reads (report_years) works none out.
"""

import hashlib
import json

import duckdb

from fin.db.conn import remembered
from fin.db.reach import tables

_SHARED = ("engagement", "notes", "rupees", "source_files")
_REGISTERS = (
    *_SHARED, "customer_groups", "disclosures", "gstr2b_lines", "ledger_accounts",
    "ledger_blocks", "ledger_entries", "mask_values", "orderbook_lines", "register_lines",
    "saved_checks", "trial_balance",
)  # fmt: skip
_BANK = (
    *_SHARED, "bank_lines", "bank_statements", "customer_collections", "customer_groups",
    "findings", "fiscal_periods", "gstr2b_lines", "ledger_accounts",
    "ledger_entries", "mask_values", "match_proposals", "orderbook_lines", "register_lines",
    "recon_match_lines", "trial_balance",
)  # fmt: skip
_GST = (*_SHARED, "gst_returns", "ledger_entries", "register_lines", "tax_ledgers")
_CUTOFF = (*_SHARED, "day_share", "fiscal_periods", "register_lines")

INPUTS: dict[str, frozenset[str]] = {
    name: frozenset(names)
    for name, names in {
        "tb_vs_statements": (
            *_SHARED, "current_facts", "fact_sources", "ledger_accounts", "stub_figures",
            "trial_balance",
        ),
        "sales_register_vs_gl": _REGISTERS,
        "purchase_register_vs_gl": _REGISTERS,
        "gl_vs_tb": (
            *_SHARED, "ledger_accounts", "ledger_blocks", "ledger_entries", "trial_balance",
        ),
        "payroll_vs_gl": (
            *_SHARED, "ledger_accounts", "ledger_blocks", "ledger_entries", "payroll_lines",
            "payroll_units",
        ),
        "bank_vs_invoices": _BANK,
        "bank_vs_tb": _BANK,
        "walkthrough": (
            *_SHARED, "recon_items", "recon_runs", "sample_lines", "samples", "walkthroughs",
        ),
        "sales_cutoff": _CUTOFF,
        "purchase_cutoff": _CUTOFF,
        "orderbook_vs_register": (
            *_SHARED, "orderbook_valued", "passthrough_customers", "register_lines",
        ),
        "gstr1_vs_sales_register": _GST,
        "gstr3b_vs_gstr1": _GST,
        "gstr3b_vs_books": _GST,
        "rcm": _GST,
        "rpt_vs_books": (
            *_SHARED, "customers", "disclosure_files", "disclosures", "ledger_entries",
            "register_lines", "related_party_matches",
        ),
        "purchase_register_vs_gstr2b": (*_SHARED, "gstr2b_lines", "register_lines"),
        "sales_vs_purchases": (
            *_SHARED, "margin_by", "register_lines", "sales_purchase_match",
        ),
    }.items()
}  # fmt: skip


_THRESHOLD = ("query_threshold",)
_BANK_RULES = (
    *_THRESHOLD,
    "fx_rate_band",
    "fx_window_days",
    "invoice_due_days",
    "match_window_days",
)
_CUTOFF_RULES = (*_THRESHOLD, "cutoff_days", "revenue_timing", "unrecorded_days")

RULE_INPUTS: dict[str, frozenset[str]] = {
    name: frozenset(
        {
            "sales_register_vs_gl": (*_THRESHOLD, "price_band"),
            "purchase_register_vs_gl": (*_THRESHOLD, "price_band"),
            "bank_vs_invoices": _BANK_RULES,
            "bank_vs_tb": _BANK_RULES,
            "sales_cutoff": _CUTOFF_RULES,
            "purchase_cutoff": _CUTOFF_RULES,
        }.get(name, _THRESHOLD)
    )
    for name in INPUTS
}


def fingerprint(con: duckdb.DuckDBPyConnection, name: str) -> str:
    """sha256 of each table `INPUTS[name]` reach (its name, row count and sum of row hashes) and of
    the values and sources of the rules `RULE_INPUTS[name]` (a result names a rule's source)."""
    return remembered(con, ("reconcile inputs", name), lambda: _fingerprint(con, name))


def _fingerprint(con: duckdb.DuckDBPyConnection, name: str) -> str:
    marks = remembered(con, ("reconcile marks",), lambda: _marks(con))
    rules = remembered(con, ("reconcile rules",), lambda: _rules(con))
    found = [[table, *marks[table]] for table in tables(con, INPUTS[name])]
    found += [[rule, rules.get(rule)] for rule in sorted(RULE_INPUTS[name])]
    return hashlib.sha256(json.dumps(found, default=str).encode("utf-8")).hexdigest()


def _rules(con: duckdb.DuckDBPyConnection) -> dict[str, list[str | None]]:
    rows = con.execute("SELECT rule, value, source FROM rule_values").fetchall()
    return {rule: [value, source] for rule, value, source in rows}


def _marks(con: duckdb.DuckDBPyConnection) -> dict[str, list[object]]:
    """Row count and sum of row hashes of every table the reconciliations reach, in one query."""
    every = tables(con, frozenset().union(*INPUTS.values()))
    each = "SELECT '{0}', count(*), sum(hash(x)) FROM main.\"{0}\" AS x"
    sql = " UNION ALL ".join(each.format(table) for table in every)
    rows = con.execute(sql).fetchall() if sql else []
    return {row[0]: [row[1], row[2]] for row in rows}

"""`fin databook <co>`: what the versioned databook holds (SPEC-22 item 13), read from the views on
the latest engagement, open or closed.

Each table is one view (`fin sql` shows the same rows): money is converted to the display unit in
SQL (`display_value`, config.toml [display]); shares and margins are fractions; every sheet has a
`class` column (`confirmed`, `management`, `inference`, `open`): the view's own, or, where the
view has none, `evidence_class` on the view's basis (`Table.evidence`). The statements are
`fin statements` rows, each with its evidence class (`fact_classes`). The Checks table is
`databook_checks` (db/schema/databook.sql): each row must read 0 and says "not 0" when it does
not, or "not computed" with the reason when an input is missing. Management figures are compared
with the books by `claims_vs_books` under playbook rule `claim_close_pct`, whose value and source
are named.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DiligenceReportUnavailable, ReportRenderFailed
from fin.audit.logger import Run
from fin.claims.store import format_rules
from fin.config import Display
from fin.db.rows import fetch_dicts
from fin.diligence import retention
from fin.diligence.engagement import company_database
from fin.display import add_macro, sql_params
from fin.paths import company_db_path
from fin.playbook.resolve import rule
from fin.statements import statement_rows

NAMED = re.compile(r"\$([a-z_]+)")


@dataclass(frozen=True)
class Table:
    """One sheet: a view's columns in order; `money` columns converted to the display unit, and
    `ratios` shown as percentages."""

    title: str
    source: str
    columns: tuple[str, ...]
    money: tuple[str, ...] = ()
    ratios: tuple[str, ...] = ()
    order: str = "1, 2"
    by_unit: bool = False
    evidence: str = ""
    evidence_column: str = "class"

    @property
    def heads(self) -> tuple[str, ...]:
        """The sheet's columns: the view's, then the evidence class when the view has none."""
        return (*self.columns, self.evidence_column) if self.evidence else self.columns

    def select(self) -> str:
        """The query: money through `display_value` (only rupee rows when `by_unit`)."""
        out = []
        for column in self.columns:
            if column not in self.money:
                out.append(column)
                continue
            shown = f"display_value({column}, $per_unit, $decimals)"
            if self.by_unit:
                shown = f"CASE WHEN unit = 'rupees' THEN {shown} ELSE {column} END"
            out.append(f"{shown} AS {column}")
        if self.evidence:
            out.append(f"{self.evidence} AS {self.evidence_column}")
        return f"SELECT {', '.join(out)} FROM {self.source} ORDER BY {self.order}"  # noqa: S608


TABLES = (
    Table(
        "Adjusted EBITDA",
        "adjusted_ebitda",
        ("period", "scope", "revenue", "reported_ebitda", "accepted_adjustments", "adjusted_ebitda",
         "investor_adjustments", "investor_ebitda", "seller_adjustments", "seller_ebitda",
         "adjusted_revenue", "reported_ebitda_margin", "adjusted_ebitda_margin",
         "proposed_adjustments", "proposed_count", "class", "class_basis", "revenue_class"),
        money=("revenue", "reported_ebitda", "accepted_adjustments", "adjusted_ebitda",
               "investor_adjustments", "investor_ebitda", "seller_adjustments", "seller_ebitda",
               "adjusted_revenue", "proposed_adjustments"),
        ratios=("reported_ebitda_margin", "adjusted_ebitda_margin"),
        order="scope, period",
    ),
    Table(
        "Bridge",
        "ebitda_bridge",
        ("period", "scope", "step", "kind", "view", "adj_id", "category", "account", "description",
         "amount", "revenue_effect", "cost_effect", "class"),
        money=("amount", "revenue_effect", "cost_effect"),
        order="scope, period, step",
    ),
    Table(
        "Working capital",
        "nwc_year_end",
        ("period", "basis", "period_end", "trade_receivables", "inventories",
         "other_current_assets", "trade_payables", "other_current_liabilities",
         "net_working_capital", "missing_components", "unmapped_ledgers", "trial_balance_file"),
        money=("trade_receivables", "inventories", "other_current_assets", "trade_payables",
               "other_current_liabilities", "net_working_capital"),
        order="period_end, period",
        evidence="evidence_class(net_working_capital IS NOT NULL, basis, NULL)",
    ),
    Table(
        "Net debt",
        "net_debt",
        ("period", "basis", "period_end", "cash", "debt", "debt_like", "net_debt",
         "proposed_items", "proposed_item_count", "unclassified_ledgers", "trial_balance_file"),
        money=("cash", "debt", "debt_like", "net_debt", "proposed_items"),
        order="n, period",
        evidence="evidence_class(net_debt IS NOT NULL, basis, NULL)",
    ),
    Table(
        "Revenue",
        "revenue_split",
        ("period", "basis", "sales_revenue", "core_revenue", "passthrough_revenue",
         "passthrough_share", "linked_purchase_cost", "core_revenue_growth", "class"),
        money=("sales_revenue", "core_revenue", "passthrough_revenue", "linked_purchase_cost"),
        ratios=("passthrough_share", "core_revenue_growth"),
        order="basis, period",
    ),
    Table(
        "Concentration",
        "customer_concentration",
        ("period", "basis", "segment", "customers", "revenue", "top1_share", "top5_share",
         "top10_share"),
        money=("revenue",),
        ratios=("top1_share", "top5_share", "top10_share"),
        evidence="evidence_class(revenue IS NOT NULL, basis, NULL)",
    ),
    Table(
        "Revenue by class",
        "revenue_by_class",
        ("period", "basis", "segment", "class", "provisional", "revenue", "provisional_revenue",
         "share", "prior_period", "prior_revenue", "growth"),
        money=("revenue", "provisional_revenue", "prior_revenue"),
        ratios=("share", "growth"),
        order="period, segment, revenue DESC, class",
        evidence="evidence_class(revenue IS NOT NULL, basis, "
        "CASE WHEN provisional THEN 'a proposed product class' END)",
        evidence_column="evidence_class",
    ),
    Table(
        "Retention",
        "retention_bases(CAST($bands AS DECIMAL(38, 2)[]))",
        ("period", "prior_period", "basis", "slice", "prior_units", "retained_units",
         "lost_units", "new_units", "prior_revenue", "retained_revenue", "lost_revenue",
         "expansion", "contraction", "new_revenue", "net_retention", "gross_retention",
         "logo_retention", "provisional_lines"),
        money=("prior_revenue", "retained_revenue", "lost_revenue", "expansion", "contraction",
               "new_revenue"),
        ratios=("net_retention", "gross_retention", "logo_retention"),
        order="period, basis, slice",
        evidence="evidence_class(prior_units > 0, 'audited', "
        "CASE WHEN provisional_lines > 0 THEN 'a proposed product class' END)",
    ),
    Table(
        "Management vs books",
        "claims_vs_books(close_share := $close) "
        "WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)",
        ("claim_id", "measure", "period", "scope", "part", "unit", "claim_value", "claim_source",
         "books_value", "books_source", "difference", "difference_share", "verdict",
         "conservative_value", "conservative_from"),
        money=("claim_value", "books_value", "difference", "conservative_value"),
        ratios=("difference_share",),
        order="claim_id",
        by_unit=True,
        evidence="evidence_class(claim_value IS NOT NULL, 'management', NULL)",
    ),
    Table(
        "Checks",
        "databook_checks",
        ("check_name", "period", "scope", "basis", "parts", "total", "difference",
         "difference_share", "status", "note"),
        money=("parts", "total", "difference"),
        ratios=("difference_share",),
        order="check_no, period, scope, basis",
    ),
)  # fmt: skip


def _rows(con: duckdb.DuckDBPyConnection, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """The query's rows, given only the named parameters it uses."""
    used = {name: params[name] for name in set(NAMED.findall(sql))}
    return fetch_dicts(con, sql, used)


def _statements(root: Path, company: str, display: Display) -> dict[str, Any]:
    """The standard statements, or why there are none (E601 is a sheet note, not a failure)."""
    try:
        return {"rows": statement_rows(root, company, display=display), "note": None}
    except ReportRenderFailed as error:
        return {"rows": [], "note": f"{error.code}: {error.message}"}


def collect(run: Run, company: str, display: Display) -> dict[str, Any]:
    """Everything the databook shows, for the latest engagement. E873 when the company has no
    database or no engagement."""
    if not company_db_path(run.root, company).is_file():
        raise DiligenceReportUnavailable(f"no database for {company}; ingest its documents first")
    close = rule(run.root, company, "claim_close_pct")
    with company_database(run, company) as con:
        engagement = fetch_dicts(
            con, "SELECT * FROM engagement ORDER BY engagement_id DESC LIMIT 1"
        )
        if not engagement:
            raise DiligenceReportUnavailable(
                f"{company} has no engagement; open one first (/diligence), then build the databook"
            )
        found = retention.rules(con, run.root, company)
        limits = found[retention.BANDS].value
        params = {
            **sql_params(display),
            "close": None if close.value is None else Decimal(str(close.value)),
            "bands": [str(b) for b in limits] if isinstance(limits, tuple) else [],
        }
        add_macro(con)
        tables = {table.title: _rows(con, table.select(), params) for table in TABLES}
        classes = fetch_dicts(
            con, "SELECT account, period, scope, class, class_basis FROM fact_classes"
        )
    return {
        "company": company,
        "engagement": engagement[0],
        "tables": tables,
        "statements": _statements(run.root, company, display),
        "classes": {(c["account"], c["period"], c["scope"]): c for c in classes},
        "checks": {
            "not_zero": sum(row["status"] == "not 0" for row in tables["Checks"]),
            "not_computed": sum(row["status"] == "not computed" for row in tables["Checks"]),
        },
        "rules": format_rules([close, found[retention.BANDS]]),
    }

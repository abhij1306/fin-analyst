"""Everything the report shows of a diligence engagement (docs/product.md F8): the engagement's
data (`fin.report.dd_data.collect`: adjusted EBITDA, working capital, reconciliations,
queries, gates, sources), the quality of earnings checks (`fin.fdd.qoe_checks`), the data
function of each FDD workstream and the forensic section's
(`fin.report.forensic_section`, SPEC-21), read on one read-only
connection. A part with no data is empty (or None for revenue visibility), so its section says it is
not loaded. Python only gathers: every figure was computed in SQL.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import VisibilityUnavailable
from fin.db.rows import fetch_dicts
from fin.diligence import inquiries, netdebt, provisions
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.disclosures.data import section_data
from fin.fdd import findings, qoe_checks, tax_data
from fin.reconcile.contract_coverage import coverage
from fin.reconcile.visibility import visibility
from fin.report import forensic_section
from fin.report.dd_data import collect as diligence_data
from fin.sampling.walkthrough import exception_lines, summaries

FDD_FIGURES: dict[str, tuple[str, str, str]] = {
    "net_debt": ("Net debt", "rupees", "net_debt"),
    "net_debt_cash": ("Cash in net debt", "rupees", "net_debt"),
    "net_debt_debt": ("Debt", "rupees", "net_debt"),
    "net_debt_debt_like": ("Debt-like items", "rupees", "net_debt"),
    "effective_tax_rate": ("Effective tax rate", "ratio", "tax_charge"),
}
_NET_DEBT = {"net_debt": "net_debt", "net_debt_cash": "cash", "net_debt_debt": "debt",
             "net_debt_debt_like": "debt_like"}  # fmt: skip

STOCK_AGE_SQL = """
SELECT period, count(*) AS items, CAST(sum(closing_value) AS DECIMAL(20, 2)) AS closing_value,
    CAST(sum(aged_over_1_year) AS DECIMAL(20, 2)) AS over_1_year,
    CAST(sum(aged_over_2_years) AS DECIMAL(20, 2)) AS over_2_years,
    CAST(sum(value_from_before) AS DECIMAL(20, 2)) AS from_before,
    count(*) FILTER (aged_over_1_year IS NULL AND value_from_before IS NULL) AS not_aged,
    count(*) FILTER (aged_over_1_year > closing_value) AS above_value
FROM stock_age GROUP BY period ORDER BY period
"""
BORROWINGS_SQL = """
SELECT period, account, covered_from, covered_to, owed_at_end, average_owed, peak_owed
FROM bank_borrowings ORDER BY period, account
"""


def collect(
    con: duckdb.DuckDBPyConnection, root: Path, company: str, scope: str, drafts: bool = False
) -> dict[str, Any]:
    """The latest engagement's data plus the FDD parts, read on `con`. Only final findings unless
    `drafts`."""
    data = diligence_data(con, root, company, scope)
    gratuity = provisions.gratuity_rules(root, company)
    topics = inquiries.inquiry_topics(root, company)
    engagement_id = data["engagement"]["engagement_id"]
    rules = qoe_checks.settings(root, company)
    data["drafts"] = drafts
    data["fdd_findings"] = findings.collect(con, engagement_id, drafts)
    data["net_debt"] = netdebt.collect(con)
    data["stock_age"] = fetch_dicts(con, STOCK_AGE_SQL)
    data["borrowings"] = fetch_dicts(con, BORROWINGS_SQL)
    data["provisions"] = provisions.collect(con, gratuity)
    data["tax"] = tax_data.collect(con)
    data["qoe_checks"] = qoe_checks.collect(con, rules, scope)
    data["disclosures"] = section_data(con, engagement_id)
    data["inquiries"] = inquiries.collect(con, engagement_id, topics)
    data["walkthroughs"] = summaries(con, engagement_id)
    data["walkthrough_exceptions"] = exception_lines(con, engagement_id)
    data["coverage"] = coverage(con, engagement_id)
    data["forensic"] = forensic_section.collect(
        con, root, company, data["engagement"], data["fdd_findings"]
    )
    try:
        data["visibility"] = visibility(con, engagement_id)
    except VisibilityUnavailable:
        data["visibility"] = None
    data = mask_tree(data, account_masker(con))
    figures = data["figures"]
    for name, column in _NET_DEBT.items():
        figures[name] = {r["period"]: r[column] for r in data["net_debt"]["net_debt"]}
    figures["effective_tax_rate"] = {
        r["period"]: r["effective_tax_rate"]
        for r in data["tax"]["tax_charge"]
        if r["scope"] == scope
    }
    return data

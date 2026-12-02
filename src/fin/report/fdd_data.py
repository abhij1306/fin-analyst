"""Everything the FDD report (templates/report/fdd.qmd, docs/product.md F8) shows: the diligence
report's data (`fin.report.dd_data.collect`: adjusted EBITDA, working capital, reconciliations,
queries, gates, sources), the quality of earnings checks (`fin.fdd.qoe_checks`), the data
function of each FDD workstream and the forensic section's
(`fin.report.forensic_section`, SPEC-21), read on one read-only
connection. A part with no data is empty (or None for revenue visibility), so its section says it is
not loaded. Python only gathers: every figure was computed in SQL.
"""

from pathlib import Path
from typing import Any

from fin.audit.errors import VisibilityUnavailable
from fin.db.conn import connect
from fin.diligence import inquiries, netdebt, provisions
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.disclosures.data import section_data
from fin.fdd import findings, qoe_checks, tax_data
from fin.paths import company_db_path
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


def collect(root: Path, company: str, scope: str, drafts: bool = False) -> dict[str, Any]:
    """The diligence report's data plus the FDD parts. Only final findings unless `drafts`. E873
    when the company has no engagement."""
    data = diligence_data(root, company, scope)
    gratuity = provisions.gratuity_rules(root, company)
    topics = inquiries.inquiry_topics(root, company)
    engagement_id = data["engagement"]["engagement_id"]
    rules = qoe_checks.settings(root, company)
    with connect(company_db_path(root, company)) as con:
        data["drafts"] = drafts
        data["fdd_findings"] = findings.collect(con, engagement_id, drafts)
        data["net_debt"] = netdebt.collect(con)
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

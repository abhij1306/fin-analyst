"""Management figures against the books (SPEC-22 item 2). A management figure (a claim) is what the
company's MIS, a pitch deck or the user states for a measure; fin never stores it as a figure, it
compares it with what the books give (table macro `claims_vs_books` in db/schema/claims.sql).

`MEASURES` is the one registry of measures a claim may name, each bound to the view or table macro
that computes its books figure (`books_measures`): its unit, which side of two disagreeing figures
is the more conservative (rule `source_conflict`), and whether it is given per product line."""

from dataclasses import dataclass

CONCENTRATION = "customer_concentration, by confirmed group when there is one (core)"
TOTAL = "customer_concentration, by confirmed group when there is one (total)"
RETENTION = "retention_by_basis (run_rate, else customer)"


@dataclass(frozen=True)
class Measure:
    name: str
    unit: str
    view: str
    conservative: str
    per_product_line: bool = False


MEASURES = {
    m.name: m
    for m in (
        Measure("revenue", "rupees", "metrics (revenue)", "lower"),
        Measure("core_revenue", "rupees", "revenue_split (core_revenue)", "lower"),
        Measure("revenue_by_product_line", "rupees", "product_revenue", "lower", True),
        Measure("revenue_by_class", "rupees", "revenue_by_class", "lower", True),
        Measure("customer_count", "count", "customer_revenue", "lower"),
        Measure("top1_share", "share", CONCENTRATION, "higher"),
        Measure("top5_share", "share", CONCENTRATION, "higher"),
        Measure("top10_share", "share", CONCENTRATION, "higher"),
        Measure("top1_share_total", "share", TOTAL, "higher"),
        Measure("top5_share_total", "share", TOTAL, "higher"),
        Measure("top10_share_total", "share", TOTAL, "higher"),
        Measure("net_retention", "share", RETENTION, "lower"),
        Measure("gross_retention", "share", RETENTION, "lower"),
        Measure("logo_retention", "share", RETENTION, "lower"),
        Measure("capex", "rupees", "current_facts (cf_capex)", "higher"),
        Measure("headcount", "count", "payroll_lines (annual files)", "lower"),
        Measure("gross_margin", "share", "metrics (gross_margin)", "lower"),
        Measure("ebitda", "rupees", "metrics (ebitda)", "lower"),
    )
}

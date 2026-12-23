"""The playbook rules of the analyses, the reports and the views (`fin.playbook.rules` holds them
all): revenue timing, the customer, payroll and hygiene thresholds, the report's rows and the
accounts of EBITDA and working capital."""

from decimal import Decimal

from fin.playbook.rule_kinds import (
    Rule,
    amount,
    bands,
    choice,
    day_count,
    ebitda_excludes,
    fraction,
    nwc_accounts,
    report_names,
    rupees,
    whole,
)

EBITDA_DEFAULT = ("finance_cost", "depreciation", "other_income:income")
KEY_METRICS_DEFAULT = (
    "fact:revenue", "revenue_growth", "ebitda", "ebitda_margin", "fact:pat", "pat_margin", "roce",
    "roe", "debt_to_equity", "current_ratio", "cfo", "free_cash_flow",
)  # fmt: skip
QUARTER_METRICS_DEFAULT = (
    "revenue", "revenue_growth", "revenue_growth_qoq", "ebitda", "ebitda_margin", "pat",
    "pat_margin", "ttm_revenue", "ttm_ebitda", "ttm_pat", "ttm_ebitda_margin", "ttm_pat_margin",
)  # fmt: skip
NWC_DEFAULT = (
    "trade_receivables:trade_receivables:1",
    "inventories:inventories:1",
    "other_current_assets:other_current_assets:1",
    "loans_current:other_current_assets:1",
    "other_financial_assets_current:other_current_assets:1",
    "trade_payables:trade_payables:-1",
    "other_current_liabilities:other_current_liabilities:-1",
    "other_financial_liabilities_current:other_current_liabilities:-1",
    "st_provisions:other_current_liabilities:-1",
)

ANALYSIS_RULES = (
    Rule(
        "revenue_timing",
        "service_days, annual_slices or invoice_date",
        choice("service_days", "annual_slices", "invoice_date"),
        "service_days",
        "the service-period recast and the reports",
        ("reconcile/timing.py",),
    ),
    Rule(
        "source_conflict",
        "conservative or ask",
        choice("conservative", "ask"),
        "conservative",
        "the figure used where two sources of the same standing disagree",
        ("source_conflicts.py", "claims/store.py"),
    ),
    Rule(
        "claim_close_pct",
        "a fraction above 0 and at most 1",
        fraction,
        Decimal("0.01"),
        "a management figure called close to the books",
        ("claims/store.py", "diligence/analysis_tables.py"),
    ),
    Rule(
        "late_billing_months",
        "a whole number from 0 to 24",
        whole(0, 24),
        6,
        "lines billed late",
        ("diligence/analysis_tables.py",),
    ),
    Rule(
        "size_bands",
        "ascending rupee limits, comma-separated",
        bands,
        (Decimal(1000000), Decimal(10000000), Decimal(50000000)),
        "customer size bands",
        ("diligence/analysis_tables.py",),
    ),
    Rule(
        "books_end_days",
        "a whole number from 0 to 90",
        whole(0, 90),
        31,
        "books cut short of the period end",
        ("diligence/hygiene.py",),
    ),
    Rule(
        "stale_receivable_years",
        "a whole number from 1 to 10",
        whole(1, 10),
        3,
        "receivables older than this",
        ("fdd/qoe_checks.py",),
    ),
    Rule(
        "cash_conversion_note",
        "a fraction above 0 and at most 1",
        fraction,
        Decimal("0.70"),
        "cash conversion below this is noted",
        ("fdd/qoe_checks.py",),
    ),
    Rule(
        "headcount_function",
        "department or vertical",
        choice("department", "vertical"),
        "department",
        "headcount by function",
        ("diligence/headcount.py",),
    ),
    Rule(
        "fx_rate_band",
        "a fraction above 0 and at most 1",
        fraction,
        Decimal("0.10"),
        "a foreign receipt within this of the invoice's rate is the same receipt",
        ("reconcile/bank_lines.py",),
    ),
    Rule(
        "price_band",
        "a fraction above 0 and at most 1",
        fraction,
        Decimal("0.10"),
        "books within this of the register's rupees are an exchange-rate line",
        ("reconcile/registers.py",),
    ),
    Rule(
        "top_customers",
        "a whole number from 1 to 1000",
        whole(1, 1000),
        10,
        "the top customers listed, and the top customers and top vendors whose contracts are "
        "checked for coverage (one count for both)",
        (
            "diligence/analysis_tables.py",
            "db/schema/customer_profile.sql",
            "reconcile/contract_coverage.py",
        ),
    ),
    Rule(
        "payroll_monthly_below",
        "rupees above 0",
        rupees,
        Decimal(150000),
        "a payroll whose median a year is below this looks monthly",
        ("diligence/payroll.py",),
    ),
    Rule(
        "report_years",
        "a whole number from 1 to 20",
        whole(1, 20),
        5,
        "the years the health report's tables show",
        ("report/data.py",),
    ),
    Rule(
        "report_quarters",
        "a whole number from 1 to 20",
        whole(1, 20),
        5,
        "the quarters the health report's quarter table shows",
        ("report/data.py",),
    ),
    Rule(
        "report_key_metrics",
        "metric names or fact:<account>, comma-separated",
        report_names(facts=True),
        KEY_METRICS_DEFAULT,
        "the rows of the health report's summary and peer tables",
        ("report/sections.py",),
    ),
    Rule(
        "report_quarter_metrics",
        "metric names, comma-separated",
        report_names(facts=False),
        QUARTER_METRICS_DEFAULT,
        "the rows of the health report's quarter table",
        ("report/sections.py",),
    ),
    Rule(
        "day_count",
        "365 or 360",
        day_count,
        365,
        "the days in a year of the receivable, inventory and payable days",
        ("db/schema/company_metrics.sql",),
    ),
    Rule(
        "nwc_accounts",
        "account:component:sign items, comma-separated",
        nwc_accounts,
        NWC_DEFAULT,
        "the accounts in net working capital, their component and sign",
        ("db/schema/diligence_nwc.sql",),
    ),
    Rule(
        "ebitda_excludes",
        "accounts, comma-separated; account:income for an income",
        ebitda_excludes,
        EBITDA_DEFAULT,
        "what EBITDA leaves out: costs added back to profit, incomes taken out",
        ("db/schema/company_metrics.sql", "diligence/adjustments.py"),
    ),
)


def _tolerance(name: str, check: str) -> Rule:
    return Rule(
        name,
        "rupees of 0 or more",
        amount,
        Decimal("100000.00"),
        f"the largest difference {check} accepts",
        ("validate/gates.py",),
    )


VALIDATION_RULES = (
    _tolerance(
        "tolerance_balance_sheet",
        "the balance sheet check (total assets against equity and liabilities)",
    ),
    _tolerance("tolerance_subtotal", "the subtotal check (a total against its lines)"),
    _tolerance(
        "tolerance_cash_flow",
        "the cash flow checks (closing cash, and profit before tax against the P&L)",
    ),
    _tolerance(
        "tolerance_cross_document",
        "a figure against the same figure in another document, and stock against inventories,",
    ),
)

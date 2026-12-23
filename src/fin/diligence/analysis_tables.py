"""The one list of analysis tables (SPEC-22): each a view or table macro of the company database
with its title, its basis in words, the playbook rules it reads, the column that holds each row's
evidence class, and the outputs that carry it. `fin analytics`, the diligence and FDD reports, the
health report, and the databook all read this list (`fin.diligence.analyses`), so an analysis added
here shows everywhere it is marked for; `fin sql` reads the same views.

Outputs: `analytics` (`fin analytics`), `reports` (the diligence and FDD reports), `health` (the
health report's analyses section), and `databook` (one sheet each, in this order). Customers and
groups are tokens in every view."""

from dataclasses import dataclass

from fin.margins import NAMES as MARGIN_NAMES
from fin.playbook.rules import known_rule

SHOWN = frozenset({"analytics", "reports", "databook"})
MONTHS = (
    "CAST($months AS STRUCT(month VARCHAR, segment VARCHAR, class VARCHAR, "
    "recurring BOOLEAN, provisional BOOLEAN, carried BOOLEAN, amount DECIMAL(38, 2))[])"
)
TOPS = tuple(f"top{n}_share" for n in (1, 5, 10, 20, 100, 300))
BY_YEAR = "by invoice year"
RETENTION_BASES = {
    "run_rate": "annualised recurring run-rate at the period end (headline)",
    "customer": f"customer, {BY_YEAR}",
    "recurring": f"recurring products, {BY_YEAR}",
    "customer_product": f"customer and product, {BY_YEAR}",
    "product_line": f"product line, {BY_YEAR}",
    "size_band": f"customer size band (by the prior year's revenue), {BY_YEAR}",
    "invoice_year": BY_YEAR,
}
RETENTION_BASIS = (
    "core customers, pass-through left out, against the previous annual period: the run-rate basis "
    "annualises the recurring lines in force at each period end; the others add up a year's "
    "invoices, so a renewal billed late or for several years moves them"
)
HEADLINE_FIRST = "period, CASE basis WHEN 'run_rate' THEN 0 ELSE 1 END, basis"
PROFILE_DIMENSIONS = {
    "size_band": "size band",
    "tenure": "tenure (years billed among the loaded years up to this one)",
    "product_lines": "product lines bought",
    "cross_sell": "cross-sell",
    "location": "invoice location",
}
REGISTER = "evidence_class(revenue IS NOT NULL, basis, NULL)"


@dataclass(frozen=True)
class Analysis:
    """One table: `source` (a view, a table macro call, or either with a WHERE) and its `columns`
    in order; `money` columns are rupees, `ratios` fractions. `evidence` is the SQL of the
    evidence class when the view has no class column, shown as `evidence_column`. `when` is SQL
    that must be true for the table to show; `labels` give a coded column's words."""

    name: str
    title: str
    source: str
    columns: tuple[str, ...]
    basis: str
    money: tuple[str, ...] = ()
    ratios: tuple[str, ...] = ()
    order: str = "1, 2"
    by_unit: bool = False
    evidence: str = ""
    evidence_column: str = "class"
    rules: tuple[str, ...] = ()
    when: str = ""
    labels: tuple[tuple[str, dict[str, str]], ...] = ()
    outputs: frozenset[str] = SHOWN

    def __post_init__(self) -> None:
        """E710 at import for a rule name the playbook does not know."""
        for rule in self.rules:
            known_rule(rule)

    @property
    def heads(self) -> tuple[str, ...]:
        """The table's columns: the view's, then the evidence class when the view has none."""
        return (*self.columns, self.evidence_column) if self.evidence else self.columns

    def select(self, display: bool) -> str:
        """The query; money through `display_value` when `display` (rupee rows only when
        `by_unit`)."""
        out = []
        for column in self.columns:
            if not display or column not in self.money:
                out.append(column)
                continue
            shown = f"display_value({column}, $per_unit, $decimals)"
            if self.by_unit:
                shown = f"CASE WHEN unit = 'rupees' THEN {shown} ELSE {column} END"
            out.append(f"{shown} AS {column}")
        if self.evidence:
            out.append(f"{self.evidence} AS {self.evidence_column}")
        return f"SELECT {', '.join(out)} FROM {self.source} ORDER BY {self.order}"  # noqa: S608


ANALYSES = (
    Analysis(
        "adjusted_ebitda", "Adjusted EBITDA", "adjusted_ebitda",
        ("period", "scope", "revenue", "reported_ebitda", "accepted_adjustments", "adjusted_ebitda",
         "investor_adjustments", "investor_ebitda", "seller_adjustments", "seller_ebitda",
         "adjusted_revenue", "reported_ebitda_margin", "adjusted_ebitda_margin",
         "proposed_adjustments", "proposed_count", "class", "class_basis", "revenue_class"),
        "statements of the engagement's periods with the accepted adjustments",
        money=("revenue", "reported_ebitda", "accepted_adjustments", "adjusted_ebitda",
               "investor_adjustments", "investor_ebitda", "seller_adjustments", "seller_ebitda",
               "adjusted_revenue", "proposed_adjustments"),
        ratios=("reported_ebitda_margin", "adjusted_ebitda_margin"), order="scope, period",
        outputs=frozenset({"databook"}),
    ),
    Analysis(
        "bridge", "Bridge", "ebitda_bridge",
        ("period", "scope", "step", "kind", "view", "adj_id", "category", "account", "description",
         "amount", "revenue_effect", "cost_effect", "class"),
        "reported EBITDA, the adjustments in both views and their subtotal, then each view's own "
        "adjustments and its total",
        money=("amount", "revenue_effect", "cost_effect"), order="scope, period, step",
        outputs=frozenset({"databook"}),
    ),
    Analysis(
        "working_capital", "Working capital", "nwc_year_end",
        ("period", "basis", "period_end", "trade_receivables", "inventories",
         "other_current_assets", "trade_payables", "other_current_liabilities",
         "net_working_capital", "missing_components", "in_net_debt", "unmapped_ledgers",
         "trial_balance_file", "class"),
        "trial balances, ledgers confirmed to working capital accounts",
        money=("trade_receivables", "inventories", "other_current_assets", "trade_payables",
               "other_current_liabilities", "net_working_capital"),
        order="period_end, period", outputs=frozenset({"databook"}),
    ),
    Analysis(
        "net_debt", "Net debt", "net_debt",
        ("period", "basis", "period_end", "cash", "debt", "debt_like", "net_debt",
         "proposed_items", "proposed_item_count", "unclassified_ledgers", "trial_balance_file",
         "class"),
        "trial balances, ledgers classed cash, debt or debt-like, and the applied items",
        money=("cash", "debt", "debt_like", "net_debt", "proposed_items"), order="n, period",
        outputs=frozenset({"databook"}),
    ),
    Analysis(
        "revenue", "Revenue", "revenue_split",
        ("period", "basis", "sales_revenue", "core_revenue", "passthrough_revenue",
         "non_customer_revenue", "passthrough_share", "linked_purchase_cost",
         "core_revenue_growth", "class"),
        "sales register by invoice period, merged customers; core, pass-through and non-customer",
        money=("sales_revenue", "core_revenue", "passthrough_revenue", "non_customer_revenue",
               "linked_purchase_cost"),
        ratios=("passthrough_share", "core_revenue_growth"), order="basis, period",
        outputs=frozenset({"databook"}),
    ),
    Analysis(
        "concentration", "Concentration", "customer_concentration",
        ("period", "basis", "segment", "customers", "revenue", *TOPS, "class"),
        "sales register, merges the user confirmed applied; share of the segment's revenue from "
        "its largest customers (total: every segment's revenue, ranking customers only)",
        money=("revenue",), ratios=TOPS, order="period, segment",
        outputs=SHOWN | {"health"},
    ),
    Analysis(
        "group_concentration", "Concentration by group", "group_concentration",
        ("period", "basis", "segment", "customers", "revenue", *TOPS, "class"),
        "the same, with the customers of a group the user confirmed counted as one; a customer "
        "with no group stands alone",
        money=("revenue",), ratios=TOPS, order="period, segment",
        outputs=SHOWN | {"health"},
    ),
    Analysis(
        "concentration_if_merged", "Concentration, waiting merges",
        "concentration_of(true, false)",
        ("period", "basis", "segment", "customers", "revenue", *TOPS, "class"),
        "as if the customer merges waiting for the user were confirmed (inference, not decided); "
        "shown beside the confirmed figures until the user decides",
        money=("revenue",), ratios=TOPS, order="period, segment",
        when="SELECT count(*) > 0 FROM customer_merges WHERE status = 'proposed'",
    ),
    Analysis(
        "top_customers", "Top customers",
        "customer_revenue WHERE rank <= (SELECT CAST(value AS INTEGER) FROM rule_values "
        "WHERE rule = 'top_customers')",
        ("period", "basis", "segment", "rank", "customer", "sector", "revenue", "share"),
        "sales register, merged customers, ranked within each segment",
        money=("revenue",), ratios=("share",), order="period, segment, rank", evidence=REGISTER,
        rules=("top_customers",),
    ),
    Analysis(
        "retention", "Retention of core customers",
        "retention_by_basis WHERE basis IN ('run_rate', 'customer')",
        ("period", "prior_period", "basis", "prior_units", "retained_units", "lost_units",
         "new_units", "net_retention", "gross_retention", "logo_retention", "class", "note"),
        RETENTION_BASIS, ratios=("net_retention", "gross_retention", "logo_retention"),
        order=HEADLINE_FIRST, labels=(("basis", RETENTION_BASES),),
        outputs=frozenset({"health"}),
    ),
    Analysis(
        "retention_bases", "Retention", "retention_bases()",
        ("period", "prior_period", "basis", "slice", "prior_units", "retained_units",
         "lost_units", "new_units", "prior_revenue", "retained_revenue", "lost_revenue",
         "expansion", "contraction", "new_revenue", "net_retention", "gross_retention",
         "logo_retention", "provisional_lines", "class", "note"),
        RETENTION_BASIS,
        money=("prior_revenue", "retained_revenue", "lost_revenue", "expansion", "contraction",
               "new_revenue"),
        ratios=("net_retention", "gross_retention", "logo_retention"),
        order=f"{HEADLINE_FIRST}, slice", rules=("size_bands", "late_billing_months"),
        labels=(("basis", RETENTION_BASES),),
    ),
    Analysis(
        "retention_bridge", "Retention bridge", "retention_bridge()",
        ("period", "prior_period", "basis", "prior_revenue", "lost_customers", "lost_revenue",
         "lost_rebilled", "lost_rebilled_share", "rebilled_settled", "contraction",
         "contraction_product_dropped", "contraction_volume", "contraction_price",
         "contraction_unexplained", "contraction_offset_product_added", "expansion",
         "returning_customers", "returning_revenue", "new_customers", "new_revenue",
         "current_revenue", "net_credits", "core_revenue", "class", "note"),
        "core customers, prior revenue to this period's: on the run-rate at the period ends "
        "(headline), and on a year's invoices; volume is quantity, in unit-years (quantity x term) "
        "for recurring lines by invoice year",
        money=("prior_revenue", "lost_revenue", "lost_rebilled", "contraction",
               "contraction_product_dropped", "contraction_volume", "contraction_price",
               "contraction_unexplained", "contraction_offset_product_added", "expansion",
               "returning_revenue", "new_revenue", "current_revenue", "net_credits",
               "core_revenue"),
        ratios=("lost_rebilled_share",), order=HEADLINE_FIRST, rules=("late_billing_months",),
        labels=(("basis", RETENTION_BASES),),
    ),
    Analysis(
        "run_rate", "Recurring run-rate", "run_rate()",
        ("period", "as_at", "run_rate", "lines", "provisional_lines", "lines_left_out",
         "left_out_share", "settled", "note", "class"),
        "core lines of recurring products in force at each period end and billed by the "
        "late-billing date, annualised over their service dates (contract dates where the line has "
        "none)",
        money=("run_rate",), ratios=("left_out_share",), rules=("late_billing_months",),
        when="SELECT count(*) > 0 FROM sales_lines WHERE recurring OR term_start IS NOT NULL",
    ),
    Analysis(
        "cohorts", "Cohorts", "customer_cohorts",
        ("cohort", "opening", "period", "cohort_customers", "active_customers", "revenue",
         "logo_retention", "revenue_retention"),
        "core customers by the first annual period with revenue; the first period includes every "
        "earlier customer, as no register before it is read",
        money=("revenue",), ratios=("logo_retention", "revenue_retention"),
        order="cohort, period",
        evidence="evidence_class(revenue IS NOT NULL, books_basis(period, 'audited'), NULL)",
    ),
    Analysis(
        "sector_mix", "Sector mix", "sector_mix",
        ("period", "basis", "segment", "sector", "customers", "revenue", "share"),
        "the sector the user confirmed; the rest is unmapped",
        money=("revenue",), ratios=("share",), order="period, segment, revenue DESC, sector",
        evidence=REGISTER, outputs=SHOWN | {"health"},
    ),
    Analysis(
        "products", "Products", "product_revenue",
        ("period", "basis", "segment", "product", "revenue", "lines", "priced_lines"),
        "sales register by product",
        money=("revenue",), order="period, segment, revenue DESC, product", evidence=REGISTER,
        outputs=frozenset({"analytics", "databook"}),
    ),
    Analysis(
        "pvm", "Price and volume", "product_pvm_summary",
        ("period", "prior_period", "continuing_products", "price_effect", "volume_effect",
         "new_revenue", "discontinued_revenue", "not_priced_change", "change", "class"),
        "change in core revenue: products with a quantity and a rate in consecutive annual "
        "periods, and the change in lines without them; volume in unit-years for "
        "recurring products",
        money=("price_effect", "volume_effect", "new_revenue", "discontinued_revenue",
               "not_priced_change", "change"),
        outputs=SHOWN | {"health"},
    ),
    Analysis(
        "pvm_products", "Price, volume, mix by product", "product_pvm",
        ("period", "prior_period", "product", "kind", "per", "prior_quantity", "quantity",
         "prior_revenue", "revenue", "prior_price", "price", "price_effect", "volume_effect",
         "mix_effect", "new_revenue", "discontinued_revenue"),
        "core products with a quantity and a rate, each against the previous annual period; "
        "prices in rupees per unit, or per unit-year (quantity x term) for a recurring product",
        money=("prior_revenue", "revenue", "price_effect", "volume_effect", "mix_effect",
               "new_revenue", "discontinued_revenue"),
        order="period, kind, product",
        evidence="weaker_class(evidence_class(true, books_basis(period, 'audited'), NULL), "
        "evidence_class(true, books_basis(prior_period, 'audited'), NULL))",
        outputs=frozenset({"analytics", "databook"}),
    ),
    Analysis(
        "revenue_by_class", "Revenue by class", "revenue_by_class",
        ("period", "basis", "segment", "class", "recurring", "provisional", "revenue",
         "provisional_revenue", "share", "prior_period", "prior_revenue", "growth"),
        "sales register by product class; a proposed class is provisional until the user "
        "confirms it",
        money=("revenue", "provisional_revenue", "prior_revenue"), ratios=("share", "growth"),
        order="period, segment, revenue DESC, class, recurring",
        evidence="evidence_class(revenue IS NOT NULL, basis, "
        "CASE WHEN provisional THEN 'a proposed product class' END)",
        evidence_column="evidence_class",
    ),
    Analysis(
        "margin_by", "Transaction margin", "margin_by",
        ("period", "basis", "level", "segment", "product_line", "lines", "matched_lines",
         "revenue", "matched_revenue", "matched_cost", "transaction_margin",
         "transaction_margin_share", "coverage", "class"),
        "core sales register lines matched to purchase register lines by Purchase Id",
        money=("revenue", "matched_revenue", "matched_cost", "transaction_margin"),
        ratios=("transaction_margin_share", "coverage"),
    ),
    Analysis(
        "margin_bridge", "Margin bridge", "margin_bridge",
        ("period", "basis", "name", "revenue", "cost", "margin", "margin_share", "source", "note",
         "class"),
        "each margin as named; a missing input leaves it empty, never 0",
        money=("revenue", "cost", "margin"), ratios=("margin_share",), order="period, step",
        labels=(("name", MARGIN_NAMES),),
    ),
    Analysis(
        "halves", "Revenue by half", f"register_halves({MONTHS})",
        ("period", "label", "basis", "segment", "class", "revenue", "prior_label",
         "prior_revenue", "growth", "note", "evidence"),
        "sales register recognised by month under the rule, by fiscal half, against the same "
        "half a year before; recurring is the recurring products of every class",
        money=("revenue", "prior_revenue"), ratios=("growth",), order="period, label, segment",
        evidence_column="evidence", rules=("revenue_timing",),
    ),
    Analysis(
        "halves_vs_year", "Halves against the year", f"halves_vs_year({MONTHS})",
        ("period", "segment", "halves", "invoiced", "difference", "class"),
        "the two halves against the year's register revenue by invoice period; the difference "
        "is the timing of the rule",
        money=("halves", "invoiced", "difference"), rules=("revenue_timing",),
    ),
    Analysis(
        "stub_vs_prior", "Stub against the prior year", f"stub_vs_prior({MONTHS})",
        ("stub", "stub_start", "stub_end", "prior_start", "prior_end", "segment", "stub_revenue",
         "prior_revenue", "growth", "comparable", "months_not_covered", "note", "basis"),
        "the stub (unaudited management accounts, never annualised) against the same months a "
        "year before",
        money=("stub_revenue", "prior_revenue"), ratios=("growth",), order="segment",
        evidence="evidence_class(stub_revenue IS NOT NULL, basis, NULL)",
        rules=("revenue_timing",),
    ),
    Analysis(
        "trail", "Top customer trail", "top_customer_trail",
        ("customer", "period", "rank", "revenue", "mark", "class"),
        "each year's top 10 core customers and their rank in every year",
        money=("revenue",),
    ),
    Analysis(
        "profile", "Customer profile", "customer_profile()",
        ("period", "dimension", "bucket", "customers", "revenue", "customer_share",
         "revenue_share", "left_censored", "class"),
        "core customers of annual periods by size band, tenure, product lines, cross-sell and "
        "location",
        money=("revenue",), ratios=("customer_share", "revenue_share"),
        order="period, dimension, bucket_no", rules=("size_bands",),
        labels=(("dimension", PROFILE_DIMENSIONS),),
    ),
    Analysis(
        "fa_additions", "Fixed-asset additions", "fa_additions",
        ("period", "register_file", "register_additions", "cash_flow_capex", "ledger_debits",
         "ledger_movement", "register_less_cash_flow", "register_less_ledgers", "vouchers_file",
         "note", "class"),
        "fixed-asset register additions against the cash flow's capex and the ledgers confirmed "
        "to fixed-asset accounts",
        money=("register_additions", "cash_flow_capex", "ledger_debits", "ledger_movement",
               "register_less_cash_flow", "register_less_ledgers"),
    ),
    Analysis(
        "fa_depreciation", "Fixed-asset depreciation", "fa_depreciation",
        ("period", "register_file", "gross_block", "additions", "depreciation",
         "capex_to_depreciation", "fully_depreciated_cost", "fully_depreciated_assets",
         "fully_depreciated_share", "assets", "incomplete_assets", "note", "class"),
        "fixed-asset register: gross block, additions against depreciation, fully depreciated "
        "assets",
        money=("gross_block", "additions", "depreciation", "fully_depreciated_cost"),
        ratios=("capex_to_depreciation", "fully_depreciated_share"),
    ),
    Analysis(
        "claims", "Management vs books",
        "claims_vs_books() WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)",
        ("claim_id", "measure", "period", "scope", "part", "unit", "claim_value", "claim_source",
         "books_value", "books_source", "difference", "difference_share", "verdict",
         "conservative_value", "conservative_from"),
        "management figures beside the books, with the conservative figure and where it is from",
        money=("claim_value", "books_value", "difference", "conservative_value"),
        ratios=("difference_share",), order="claim_id", by_unit=True,
        evidence="evidence_class(claim_value IS NOT NULL, 'management', NULL)",
        rules=("claim_close_pct",), outputs=frozenset({"reports", "databook"}),
    ),
    Analysis(
        "checks", "Checks", "databook_checks",
        ("check_name", "period", "scope", "basis", "parts", "total", "difference",
         "difference_share", "status", "note"),
        "each row must read 0; not computed names the missing input",
        money=("parts", "total", "difference"), ratios=("difference_share",),
        order="check_no, period, scope, basis", outputs=frozenset({"databook"}),
    ),
)  # fmt: skip
BY_NAME = {a.name: a for a in ANALYSES}

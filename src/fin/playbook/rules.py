"""The rules fin reads from the playbook (SPEC-22 section 0): each standing choice fin encodes,
with the values it allows, fin's default and its readers. A spec that adds a standing choice adds it
here, never as a constant in code; Python resolves its value with `fin.playbook.rule` (or
`fin.playbook.values.read` on an open company database) and a view reads the table `rule_values`
(SPEC-23 row 4). Each reader, a module under src/fin or a schema file, names the rule; a test checks
that every rule has one."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from fin.audit.errors import PlaybookEntryInvalid

Value = str | int | Decimal | tuple[Decimal, ...] | tuple[str, ...] | None
MAX_BANDS = 20
MAX_ITEMS = 60
ACCOUNT = re.compile(r"[a-z][a-z0-9_]{0,79}")
NWC_COMPONENTS = (
    "trade_receivables",
    "inventories",
    "other_current_assets",
    "trade_payables",
    "other_current_liabilities",
)


@dataclass(frozen=True)
class Rule:
    name: str
    allowed: str
    parse: Callable[[str], Value]
    default: Value
    used_by: str
    readers: tuple[str, ...]


def _choice(*values: str) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if text not in values:
            raise ValueError(f"use one of {', '.join(values)}")
        return text

    return parse


def _whole(low: int, high: int) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
            raise ValueError(f"use a whole number from {low} to {high}")
        return int(text)

    return parse


def _number(text: str) -> Decimal:
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{text[:20]!r} is not a number") from exc
    if not number.is_finite():
        raise ValueError(f"{text[:20]!r} is not a number")
    return number


def _fraction(text: str) -> Value:
    number = _number(text)
    if not Decimal(0) < number <= Decimal(1):
        raise ValueError("use a fraction above 0 and at most 1, such as 0.05")
    return number


def _bands(text: str) -> Value:
    limits = tuple(_number(part.strip()) for part in text.split(","))
    if not 0 < len(limits) <= MAX_BANDS or limits[0] <= 0:
        raise ValueError(f"use 1 to {MAX_BANDS} rupee limits above 0, comma-separated")
    if any(later <= earlier for earlier, later in pairwise(limits)):
        raise ValueError("use rupee limits in ascending order, comma-separated")
    return limits


def _rupees(text: str) -> Value:
    number = _number(text.replace(",", ""))
    if number <= 0:
        raise ValueError("use rupees above 0, such as 150000")
    return number


def _items(text: str) -> list[str]:
    items = [part.strip() for part in text.split(",")]
    if not 0 < len(items) <= MAX_ITEMS or not all(items):
        raise ValueError(f"use 1 to {MAX_ITEMS} items, comma-separated")
    return items


def _account(name: str) -> str:
    if not ACCOUNT.fullmatch(name):
        raise ValueError(f"{name[:40]!r} is not an account name (fin map accounts lists them)")
    return name


def _ebitda_excludes(text: str) -> Value:
    """Accounts kept out of EBITDA: `account` is a cost added back, `account:income` an income
    taken out."""
    found: list[str] = []
    for item in _items(text):
        name, _, kind = item.partition(":")
        if kind not in ("", "income"):
            raise ValueError(f"{item[:40]!r}: write account, or account:income for an income")
        found.append(_account(name.strip()) + (":income" if kind else ""))
    names = [item.partition(":")[0] for item in found]
    if len(set(names)) != len(names):
        raise ValueError("name each account once")
    return tuple(found)


def _nwc_accounts(text: str) -> Value:
    """The working-capital accounts: `account:component:sign`, sign 1 (an asset) or -1."""
    found: list[str] = []
    for item in _items(text):
        parts = [part.strip() for part in item.split(":")]
        if len(parts) != 3 or parts[1] not in NWC_COMPONENTS or parts[2] not in ("1", "-1"):
            raise ValueError(
                f"{item[:60]!r}: write account:component:sign, the component one of "
                f"{', '.join(NWC_COMPONENTS)} and the sign 1 or -1"
            )
        found.append(f"{_account(parts[0])}:{parts[1]}:{parts[2]}")
    names = [item.split(":")[0] for item in found]
    if len(set(names)) != len(names):
        raise ValueError("name each account once")
    return tuple(found)


def _report_names(facts: bool) -> Callable[[str], Value]:
    """Metric names, comma-separated; with `facts`, `fact:<account>` too (an account's figure).
    Whether each exists is checked against metric_definitions when the report uses it."""

    def parse(text: str) -> Value:
        found = _items(text)
        for item in found:
            name = item.removeprefix("fact:") if facts else item
            if not ACCOUNT.fullmatch(name):
                kind = "a metric name, or fact:<account>" if facts else "a metric name"
                raise ValueError(f"{item[:40]!r} is not {kind}")
        if len(set(found)) != len(found):
            raise ValueError("name each item once")
        return tuple(found)

    return parse


def _day_count(text: str) -> Value:
    if text not in ("360", "365"):
        raise ValueError("use 365 or 360")
    return int(text)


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

RULES = {
    rule.name: rule
    for rule in (
        Rule(
            "revenue_timing",
            "service_days, annual_slices or invoice_date",
            _choice("service_days", "annual_slices", "invoice_date"),
            "service_days",
            "the service-period recast and the reports",
            ("reconcile/timing.py",),
        ),
        Rule(
            "source_conflict",
            "conservative or ask",
            _choice("conservative", "ask"),
            "conservative",
            "the figure used where two sources of the same standing disagree",
            ("source_conflicts.py", "claims/store.py"),
        ),
        Rule(
            "claim_close_pct",
            "a fraction above 0 and at most 1",
            _fraction,
            None,
            "a management figure called close to the books",
            ("claims/store.py", "diligence/analysis_tables.py"),
        ),
        Rule(
            "late_billing_months",
            "a whole number from 0 to 24",
            _whole(0, 24),
            6,
            "lines billed late",
            ("diligence/analysis_tables.py",),
        ),
        Rule(
            "size_bands",
            "ascending rupee limits, comma-separated",
            _bands,
            (Decimal(1000000), Decimal(10000000), Decimal(50000000)),
            "customer size bands",
            ("diligence/analysis_tables.py",),
        ),
        Rule(
            "books_end_days",
            "a whole number from 0 to 90",
            _whole(0, 90),
            31,
            "books cut short of the period end",
            ("diligence/hygiene.py",),
        ),
        Rule(
            "stale_receivable_years",
            "a whole number from 1 to 10",
            _whole(1, 10),
            3,
            "receivables older than this",
            ("fdd/qoe_checks.py",),
        ),
        Rule(
            "cash_conversion_note",
            "a fraction above 0 and at most 1",
            _fraction,
            Decimal("0.70"),
            "cash conversion below this is noted",
            ("fdd/qoe_checks.py",),
        ),
        Rule(
            "headcount_function",
            "department or vertical",
            _choice("department", "vertical"),
            "department",
            "headcount by function",
            ("diligence/headcount.py",),
        ),
        Rule(
            "fx_rate_band",
            "a fraction above 0 and at most 1",
            _fraction,
            Decimal("0.10"),
            "a foreign receipt within this of the invoice's rate is the same receipt",
            ("reconcile/bank_lines.py",),
        ),
        Rule(
            "price_band",
            "a fraction above 0 and at most 1",
            _fraction,
            Decimal("0.10"),
            "books within this of the register's rupees are an exchange-rate line",
            ("reconcile/registers.py",),
        ),
        Rule(
            "top_customers",
            "a whole number from 1 to 1000",
            _whole(1, 1000),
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
            _rupees,
            Decimal(150000),
            "a payroll whose median a year is below this looks monthly",
            ("diligence/payroll.py",),
        ),
        Rule(
            "report_years",
            "a whole number from 1 to 20",
            _whole(1, 20),
            5,
            "the years the health report's tables show",
            ("report/data.py",),
        ),
        Rule(
            "report_quarters",
            "a whole number from 1 to 20",
            _whole(1, 20),
            5,
            "the quarters the health report's quarter table shows",
            ("report/data.py",),
        ),
        Rule(
            "report_key_metrics",
            "metric names or fact:<account>, comma-separated",
            _report_names(facts=True),
            KEY_METRICS_DEFAULT,
            "the rows of the health report's summary and peer tables",
            ("report/sections.py",),
        ),
        Rule(
            "report_quarter_metrics",
            "metric names, comma-separated",
            _report_names(facts=False),
            QUARTER_METRICS_DEFAULT,
            "the rows of the health report's quarter table",
            ("report/sections.py",),
        ),
        Rule(
            "day_count",
            "365 or 360",
            _day_count,
            365,
            "the days in a year of the receivable, inventory and payable days",
            ("db/schema/company_metrics.sql",),
        ),
        Rule(
            "nwc_accounts",
            "account:component:sign items, comma-separated",
            _nwc_accounts,
            NWC_DEFAULT,
            "the accounts in net working capital, their component and sign",
            ("db/schema/diligence_nwc.sql",),
        ),
        Rule(
            "ebitda_excludes",
            "accounts, comma-separated; account:income for an income",
            _ebitda_excludes,
            EBITDA_DEFAULT,
            "what EBITDA leaves out: costs added back to profit, incomes taken out",
            ("db/schema/company_metrics.sql", "diligence/adjustments.py"),
        ),
    )
}


def known_rule(name: str) -> Rule:
    """The rule called `name`. E710 for an unknown one."""
    rule = RULES.get(name)
    if rule is None:
        raise PlaybookEntryInvalid(
            f"unknown rule {name[:40]!r}; use one of {', '.join(RULES)}"
        ).with_context(rule=name)
    return rule


def parse_value(name: str, text: str) -> Value:
    """The typed value of `text` for the rule. E710 for an unknown rule or a value it does not
    allow."""
    rule = known_rule(name)
    try:
        return rule.parse(text.strip())
    except ValueError as exc:
        raise PlaybookEntryInvalid(f"{text[:40]!r} is not a value of {name}: {exc}").with_context(
            rule=name, value=text
        ) from exc


def format_value(value: Value) -> str:
    """A value as the playbook stores and output shows it."""
    if value is None:
        return "not set"
    if isinstance(value, tuple):
        return ",".join(str(limit) for limit in value)
    return str(value)

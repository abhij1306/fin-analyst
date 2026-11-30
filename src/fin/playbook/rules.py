"""The rules fin reads from the playbook (SPEC-22 section 0): each standing choice fin encodes,
with the values it allows and fin's default. A spec that adds a standing choice adds it here, never
as a constant in code; its value is resolved with `fin.playbook.rule`."""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from fin.audit.errors import PlaybookEntryInvalid

Value = str | int | Decimal | tuple[Decimal, ...] | None
MAX_BANDS = 20


@dataclass(frozen=True)
class Rule:
    name: str
    allowed: str
    parse: Callable[[str], Value]
    default: Value
    used_by: str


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


RULES = {
    rule.name: rule
    for rule in (
        Rule(
            "revenue_timing",
            "service_days or annual_slices",
            _choice("service_days", "annual_slices"),
            "service_days",
            "the service-period recast and the reports",
        ),
        Rule(
            "source_conflict",
            "conservative or ask",
            _choice("conservative", "ask"),
            "conservative",
            "the figure used where two sources of the same standing disagree",
        ),
        Rule(
            "claim_close_pct",
            "a fraction above 0 and at most 1",
            _fraction,
            None,
            "a management figure called close to the books",
        ),
        Rule(
            "late_billing_months",
            "a whole number from 0 to 24",
            _whole(0, 24),
            6,
            "lines billed late",
        ),
        Rule(
            "size_bands",
            "ascending rupee limits, comma-separated",
            _bands,
            (Decimal(1000000), Decimal(10000000), Decimal(50000000)),
            "customer size bands",
        ),
        Rule(
            "books_end_days",
            "a whole number from 0 to 90",
            _whole(0, 90),
            31,
            "books cut short of the period end",
        ),
        Rule(
            "stale_receivable_years",
            "a whole number from 1 to 10",
            _whole(1, 10),
            3,
            "receivables older than this",
        ),
        Rule(
            "cash_conversion_note",
            "a fraction above 0 and at most 1",
            _fraction,
            Decimal("0.70"),
            "cash conversion below this is noted",
        ),
        Rule(
            "headcount_function",
            "department or vertical",
            _choice("department", "vertical"),
            "department",
            "headcount by function",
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

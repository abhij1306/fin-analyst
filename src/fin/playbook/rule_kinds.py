"""The kinds of value a playbook rule takes: `Rule` (name, allowed values in words, parser, fin's
default, what it is used for and the code that reads it) and the parsers that turn the text a
playbook entry holds into the typed value (ValueError naming what is allowed). The rules themselves
are in `fin.playbook.rules`."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import pairwise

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


def choice(*values: str) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if text not in values:
            raise ValueError(f"use one of {', '.join(values)}")
        return text

    return parse


def whole(low: int, high: int) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
            raise ValueError(f"use a whole number from {low} to {high}")
        return int(text)

    return parse


def number(text: str) -> Decimal:
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{text[:20]!r} is not a number") from exc
    if not number.is_finite():
        raise ValueError(f"{text[:20]!r} is not a number")
    return number


def fraction(text: str) -> Value:
    found = number(text)
    if not Decimal(0) < found <= Decimal(1):
        raise ValueError("use a fraction above 0 and at most 1, such as 0.05")
    return found


def bands(text: str) -> Value:
    limits = tuple(number(part.strip()) for part in text.split(","))
    if not 0 < len(limits) <= MAX_BANDS or limits[0] <= 0:
        raise ValueError(f"use 1 to {MAX_BANDS} rupee limits above 0, comma-separated")
    if any(later <= earlier for earlier, later in pairwise(limits)):
        raise ValueError("use rupee limits in ascending order, comma-separated")
    return limits


def rupees(text: str) -> Value:
    found = number(text.replace(",", ""))
    if found <= 0:
        raise ValueError("use rupees above 0, such as 150000")
    return found


def paise(text: str) -> Value:
    """Rupees at or above 0 to the paisa, such as the query threshold, which SQL reads as
    DECIMAL(20, 2): a third decimal place would make the two disagree."""
    found = number(text.replace(",", ""))
    if found < 0 or int(found.as_tuple().exponent) < -2:
        raise ValueError("use rupees of 0 or more with at most 2 decimal places, such as 100000")
    return found


def items(text: str) -> list[str]:
    items = [part.strip() for part in text.split(",")]
    if not 0 < len(items) <= MAX_ITEMS or not all(items):
        raise ValueError(f"use 1 to {MAX_ITEMS} items, comma-separated")
    return items


def account(name: str) -> str:
    if not ACCOUNT.fullmatch(name):
        raise ValueError(f"{name[:40]!r} is not an account name (fin map accounts lists them)")
    return name


def ebitda_excludes(text: str) -> Value:
    """Accounts kept out of EBITDA: `account` is a cost added back, `account:income` an income
    taken out."""
    found: list[str] = []
    for item in items(text):
        name, _, kind = item.partition(":")
        if kind not in ("", "income"):
            raise ValueError(f"{item[:40]!r}: write account, or account:income for an income")
        found.append(account(name.strip()) + (":income" if kind else ""))
    names = [item.partition(":")[0] for item in found]
    if len(set(names)) != len(names):
        raise ValueError("name each account once")
    return tuple(found)


def nwc_accounts(text: str) -> Value:
    """The working-capital accounts: `account:component:sign`, sign 1 (an asset) or -1."""
    found: list[str] = []
    for item in items(text):
        parts = [part.strip() for part in item.split(":")]
        if len(parts) != 3 or parts[1] not in NWC_COMPONENTS or parts[2] not in ("1", "-1"):
            raise ValueError(
                f"{item[:60]!r}: write account:component:sign, the component one of "
                f"{', '.join(NWC_COMPONENTS)} and the sign 1 or -1"
            )
        found.append(f"{account(parts[0])}:{parts[1]}:{parts[2]}")
    names = [item.split(":")[0] for item in found]
    if len(set(names)) != len(names):
        raise ValueError("name each account once")
    return tuple(found)


def report_names(facts: bool) -> Callable[[str], Value]:
    """Metric names, comma-separated; with `facts`, `fact:<account>` too (an account's figure).
    Whether each exists is checked against metric_definitions when the report uses it."""

    def parse(text: str) -> Value:
        found = items(text)
        for item in found:
            name = item.removeprefix("fact:") if facts else item
            if not ACCOUNT.fullmatch(name):
                kind = "a metric name, or fact:<account>" if facts else "a metric name"
                raise ValueError(f"{item[:40]!r} is not {kind}")
        if len(set(found)) != len(found):
            raise ValueError("name each item once")
        return tuple(found)

    return parse


def day_count(text: str) -> Value:
    if text not in ("360", "365"):
        raise ValueError("use 365 or 360")
    return int(text)


def amount(text: str) -> Value:
    """Rupees at or above 0, such as a tolerance (a difference this size still passes)."""
    found = number(text.replace(",", ""))
    if found < 0:
        raise ValueError("use rupees of 0 or more, such as 100000")
    return found


def names(text: str) -> Value:
    """Different names in lower-case letters, digits and '_', comma-separated."""
    found = items(text)
    if not all(ACCOUNT.fullmatch(item) for item in found):
        raise ValueError("use names in lower-case letters, digits and '_', such as other")
    if len(set(found)) != len(found):
        raise ValueError("name each item once")
    return tuple(found)


def at_least(low: int) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if not text.isascii() or not text.isdigit() or int(text) < low:
            raise ValueError(f"use a whole number, at least {low}")
        return int(text)

    return parse


def positive(text: str) -> Value:
    """A number above 0, such as a factor or rupees."""
    found = number(text.replace(",", ""))
    if found <= 0:
        raise ValueError("use a number above 0")
    return found


def share(text: str) -> Value:
    """A fraction above 0 and below 1."""
    found = number(text)
    if not Decimal(0) < found < Decimal(1):
        raise ValueError("use a fraction above 0 and below 1, such as 0.02")
    return found


THRESHOLD = "query_threshold"


def rupees_or_threshold(text: str) -> Value:
    """Rupees above 0, or `query_threshold` (the engagement's query threshold)."""
    return THRESHOLD if text == THRESHOLD else rupees(text)


def labels(text: str) -> Value:
    """Words as a document prints them (voucher types, bank remarks, accounts), comma-separated;
    a repeat is kept once."""
    return tuple(dict.fromkeys(items(text)))


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def weekdays(text: str) -> Value:
    found = items(text)
    if not all(day in WEEKDAYS for day in found):
        raise ValueError(f"use weekday names: {', '.join(WEEKDAYS)}")
    return tuple(dict.fromkeys(found))


def _day(text: str) -> str:
    problem = f"{text[:20]!r}: use MM-DD (every year) or YYYY-MM-DD"
    try:
        if re.fullmatch(r"\d{2}-\d{2}", text):
            return date(2024, int(text[:2]), int(text[3:])).strftime("%m-%d")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(problem) from exc
    raise ValueError(problem)


def account_ledgers(text: str) -> Value:
    """`account=ledger` pairs, separated by ';' (a ledger's name may have a comma)."""
    found = [part.strip() for part in text.split(";") if part.strip()]
    if not found or any(not all(x.strip() for x in p.partition("=")) for p in found):
        raise ValueError("write account=ledger, several separated by ';'")
    pairs = [tuple(x.strip() for x in part.split("=", 1)) for part in found]
    if any(len({pair[side] for pair in pairs}) != len(pairs) for side in (0, 1)):
        raise ValueError("name each account and each ledger once")
    return tuple("=".join(pair) for pair in pairs)


def dates(text: str) -> Value:
    return tuple(dict.fromkeys(_day(item) for item in items(text)))


def limits(text: str) -> Value:
    """Rupee amounts above 0, comma-separated, kept in ascending order."""
    found = [number(item.replace(" ", "")) for item in text.split(",") if item.strip()]
    if not 0 < len(found) <= MAX_ITEMS or not all(n > 0 for n in found):
        raise ValueError(f"use 1 to {MAX_ITEMS} rupee amounts above 0, comma-separated")
    return tuple(sorted(set(found)))


def show(value: object) -> str:
    """A value as output shows it and a forensic run records it: lists comma-separated, a number
    in plain digits (1000, never 1E+3)."""
    if value is None:
        return "not set"
    if isinstance(value, list | tuple):
        return ", ".join(show(v) for v in value)
    if isinstance(value, Decimal):
        return format(value.normalize() if value == value.to_integral_value() else value, "f")
    return str(value)

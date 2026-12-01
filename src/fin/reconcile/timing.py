"""How the recast recognises a sales line's amount (rule `revenue_timing`, SPEC-22 item 3 and owner
decision 8). The engagement's rule is read from the playbook (`fin.playbook`); each value is one
branch of `recognised`, so a further value is one more branch:

- `service_days` (fin's default): the amount is spread straight-line over the service days, by
  month (`spread`);
- `annual_slices`: the service period is cut into contract years from its start; each year's share
  of the amount (by its days) is recognised in full in one month: the first year in the month the
  line is billed, each later year in the month it starts, never before the line is billed;
- `invoice_date`: the amount is recognised in the month the line is billed, as booked: the recast
  and the sales cut-off have nothing to recast and say so (`NOTHING`).

Shares are rounded to paise on the running total, so the months add up to the amount exactly.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from fin.playbook.resolve import DEFAULT, Resolved, resolve
from fin.playbook.rules import RULES
from fin.playbook.store import load
from fin.reconcile.base import ZERO, month_of

CENT = Decimal("0.01")
RULE = "revenue_timing"
SERVICE_DAYS = "service_days"
ANNUAL_SLICES = "annual_slices"
INVOICE_DATE = "invoice_date"
LABELS = {
    SERVICE_DAYS: "Service-period recast",
    ANNUAL_SLICES: "Annual-slice recast",
    INVOICE_DATE: "Invoice-date recast",
}


@dataclass(frozen=True)
class Timing:
    value: str
    source: str

    @property
    def text(self) -> str:
        """The rule as every output that used it names it."""
        return f"revenue_timing = {self.value} ({self.source})"

    @property
    def label(self) -> str:
        return LABELS[self.value]

    @property
    def nothing(self) -> str | None:
        """What the recast and the sales cut-off say under `invoice_date`; None otherwise."""
        return nothing_text(self.value, self.source)


def nothing_text(value: str, source: str) -> str | None:
    """'recognised on invoice date (playbook P-004): nothing to recast' under `invoice_date`."""
    if value != INVOICE_DATE:
        return None
    return f"recognised on invoice date ({source}): nothing to recast"


def timing_of(root: Path | None, company: str, engagement_id: int) -> Timing:
    """The engagement's `revenue_timing`: its confirmed playbook entry, else one for every company,
    else fin's default. Without a data folder (a gate context built by hand) there is no playbook,
    so fin's default. E712 when playbook.toml cannot be read."""
    if root is None:
        return Timing(str(RULES[RULE].default), DEFAULT)
    found: Resolved = resolve(load(root).entries, RULE, company, engagement_id)
    return Timing(str(found.value), found.source)


def _by_running_total(amount: Decimal, weights: list[tuple[str, int]]) -> dict[str, Decimal]:
    """The amount over the keys in proportion to their weights, each rounded on the running total
    (a key may repeat: its shares add up)."""
    total = sum(weight for _, weight in weights)
    shares: dict[str, Decimal] = {}
    done, before = 0, ZERO
    for key, weight in weights:
        done += weight
        upto = (amount * done / total).quantize(CENT, ROUND_HALF_UP)
        shares[key] = shares.get(key, ZERO) + upto - before
        before = upto
    return shares


def spread(amount: Decimal, start: date, end: date) -> dict[str, Decimal]:
    """The amount over the service days, by month: each month the share of days up to its end,
    rounded to paise once, less the months before. Any run of months then adds up to its own
    days' share rounded once (a year's recast is not off by a paisa per month), and the months add
    up to the amount."""
    days: dict[str, int] = {}
    day = start
    while day <= end:
        days[month_of(day)] = days.get(month_of(day), 0) + 1
        day += timedelta(days=1)
    return _by_running_total(amount, list(days.items()))


def year_after(day: date) -> date:
    """The same day a year later (29 February becomes 28 February)."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


def contract_years(start: date, end: date) -> list[tuple[date, date]]:
    """The service period cut into contract years from its start; the last one may be short."""
    years = []
    while start <= end:
        nxt = year_after(start)
        years.append((start, min(end, nxt - timedelta(days=1))))
        start = nxt
    return years


def slices(amount: Decimal, billed: date, start: date, end: date) -> dict[str, Decimal]:
    """`annual_slices`: each contract year's share by its days, in full in one month: the first
    in the month billed, each later one in the month it starts or, if later, the month billed."""
    billed_month = month_of(billed)
    weights = [
        (billed_month if n == 0 else max(month_of(first), billed_month), (last - first).days + 1)
        for n, (first, last) in enumerate(contract_years(start, end))
    ]
    return _by_running_total(amount, weights)


def recognised(
    timing: str, amount: Decimal, billed: date, start: date, end: date
) -> dict[str, Decimal]:
    """The amount of a line with a usable service period, by the month it is recognised in."""
    if timing == ANNUAL_SLICES:
        return slices(amount, billed, start, end)
    if timing == INVOICE_DATE:
        return {month_of(billed): amount}
    return spread(amount, start, end)

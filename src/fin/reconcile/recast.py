"""service_recast (docs/product.md D6): the sales register's service dates drive the recast.

Each sales line's Amount in Rs (before GST) with a usable service period (start and end dates, end
not before start) is recognised by the engagement's rule `revenue_timing` (`fin.reconcile.timing`):
spread straight-line over its service days (`service_days`, fin's default) or one contract year at a
time (`annual_slices`), rounded on the running total so the whole adds up exactly. The period line
names the rule and where its value came from.
A line with no usable service dates is recognised on its invoice date and listed. The recast of a
period is compared with what was booked in it: the register's amount by invoice date. Left is the
recast, right is booked; difference = recast - booked is the period's revenue effect, proposed as
a `recast` adjustment (`fin.reconcile.recast_run`). Only the annual periods of the engagement are
recast; the stub is not. Lines, per period:

- period: the recast against booked for the period (the revenue effect); a roll-up, listed. With
  no register line dated in the period, booked is missing (None), not zero;
- cost: the purchase cost matched to the recast sales lines (`sales_purchase_match`: by Purchase Id,
  or by the sales invoice the purchase names)
  spread over the same service period, against the cost of the lines dated in the period; its
  difference is the period's cost effect, so the EBITDA effect is revenue less cost. The note gives
  the share of the revenue moved that has no matched purchase. No such line when nothing moved;
- cost_not_known, not_reconciled: when more than UNMATCHED_SHARE of the revenue moved is of products
  not classed as an own service and has no matched purchase, how much: the EBITDA effect is then not
  known, and the adjustment cannot be accepted (`fin.diligence.adjustments`);
- month: the same per month of the period; a roll-up, listed;
- schedule: per invoice number whose recast and booked amounts in the period differ; a roll-up,
  listed. The differences of these lines add up to the period's;
- each period and schedule side names the register rows (file sheet!row) it adds up;
- coverage, not_reconciled: what is recognised on its invoice date and needs no service dates, added
  up: goods (a product whose confirmed class is neither recurring nor a service), or every
  undated line under the rule `invoice_date`; listed;
- invoice, kind undated: any other sales invoice with no usable service dates. Its amount is
  recognised on the invoice date. At or above the threshold it needs a query
  (`fin query raise --items`); below
  it, it is listed. The note names a contract Claude read for the customer or invoice, as evidence
  only.

When no sales line has service dates (goods sold on delivery) there is nothing to recast: the period
line alone, saying so. In the register's first year, with revenue moved out of it, the
period line says that the recast is understated.

Contracts are never the source of the schedule: fin only shows them beside a line.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import RecastCannotRun
from fin.db.conn import remembered
from fin.diligence.engagement import rupees
from fin.periods import Period, shift, stored
from fin.playbook import values
from fin.reconcile.base import (
    ZERO,
    Computed,
    count_text,
    input_hash,
    make_line,
    month_of,
    rows_text,
)
from fin.reconcile.sales_purchases import OWN
from fin.reconcile.timing import Timing, recognised, timing_of

NAME = "service_recast"
CATEGORY = "recast"
SUPERSEDED = "superseded by recast run"
NO_SERVICE_DATES = (
    "no sales line has service dates: revenue stays on its invoice date, nothing to recast"
)
_LINES = """
SELECT f.file_id, f.file_name, r.sheet, r."row", r.invoice_no, r.invoice_date,
       r.service_start, r.service_end, r.amount_inr, r.customer,
       coalesce(k.status = 'confirmed' AND NOT k.recurring
                AND revenue_class(k.class, k.own_goods) NOT IN ('own_service', 'one_time'),
                false) AS goods,
       CASE WHEN k.status IN ('proposed', 'confirmed') THEN revenue_class(k.class, k.own_goods)
            END AS class
FROM register_lines r JOIN source_files f USING (file_id)
LEFT JOIN product_classes k ON k.product = r.product
WHERE f.engagement_id = ? AND f.kind = 'registers' AND f.status = 'loaded' AND r.kind = 'sales'
ORDER BY f.file_id, r.sheet, r."row"
"""
Ref = tuple[str, str, int]
_Contracts = dict[tuple[str | None, str | None], list[tuple[int, str]]]
Effect = tuple[Decimal, Decimal]
UNMATCHED_SHARE = Decimal("0.05")
COST_NOT_KNOWN = "cost_not_known"
_Costs = dict[tuple[int, str, int], tuple[Decimal, date]]


Files = Counter[tuple[str, str]]


@dataclass
class Sale:
    """One invoice number's lines of the register (the undated ones are kept apart)."""

    key: str
    customer: str | None
    refs: list[tuple[str, str, int]] = field(default_factory=list)
    amount: Decimal = ZERO
    note: str = ""
    first: date | None = None
    last: date | None = None


def months_of(year: Period) -> list[str]:
    """The months ('2024-04') of a year as the company's calendar defines it (FY25 with April
    years: twelve, April to March; a fifteen-month first year: fifteen)."""
    return [f"{d:%Y-%m}" for d in (shift(year.start, n) for n in range(year.months))]


def usable(start: date | None, end: date | None) -> bool:
    return start is not None and end is not None and end >= start


def _lines(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[Any]:
    """The sales register lines, read once per state of the database (`remembered`)."""
    key = ("recast lines", engagement_id)
    return remembered(
        con, key, lambda: con.execute(_LINES, [engagement_id]).fetchall(), shared=True
    )


def has_lines(con: duckdb.DuckDBPyConnection, engagement_id: int) -> bool:
    return bool(_lines(con, engagement_id))


def matched_costs(con: duckdb.DuckDBPyConnection) -> _Costs:
    """(file, sheet, row) of each sales line matched to a purchase -> its share of the cost and the
    day the purchase was first invoiced."""
    rows = con.execute(
        'SELECT file_id, sheet, "row", cost_share, purchase_date FROM sales_purchase_match '
        "WHERE matched"
    ).fetchall()
    return {(file_id, sheet, row): (cost, billed) for file_id, sheet, row, cost, billed in rows}


def _contract_notes(con: duckdb.DuckDBPyConnection, engagement_id: int) -> _Contracts:
    """The customer contracts Claude read, as text (evidence only): (invoice number, None) or
    (None, customer) -> [(contract_id, text)]."""
    found: _Contracts = {}
    for cid, start, end, page, file, invoice_no, customer in con.execute(
        "SELECT contract_id, start_date, end_date, page, file_name, invoice_no, "
        "CASE WHEN invoice_no IS NULL THEN counterparty END FROM contracts "
        "WHERE engagement_id = ? AND party_kind = 'customer' ORDER BY contract_id",
        [engagement_id],
    ).fetchall():
        text = f"contract #{cid} ({file} p.{page}) says {start} to {end}"
        found.setdefault((invoice_no, customer), []).append((cid, text))
    return found


def _contract_note(contracts: _Contracts, sale: Sale) -> str:
    """The contracts read for the invoice or its customer, as text."""
    mine = [*contracts.get((sale.key, None), [])]
    if sale.customer is not None:
        mine += contracts.get((None, sale.customer), [])
    return "; ".join(text for _, text in sorted(mine))


@dataclass
class _Tally:
    """What the register's lines add up to inside the period's months."""

    inside: set[str]
    timing: Timing
    recast: dict[str, Decimal] = field(default_factory=dict)
    booked: dict[str, Decimal] = field(default_factory=dict)
    counts: dict[str, tuple[Files, Files]] = field(default_factory=dict)
    schedule: dict[str, list[Decimal]] = field(default_factory=dict)
    refs: dict[str, tuple[list[Ref], list[Ref]]] = field(default_factory=dict)
    notes: dict[str, set[str]] = field(default_factory=dict)
    undated: dict[str, Sale] = field(default_factory=dict)
    aside: Sale = field(default_factory=lambda: Sale("no service dates needed", None))
    aside_numbers: set[str] = field(default_factory=set)
    costs: _Costs = field(default_factory=dict)
    recast_cost: Decimal = ZERO
    booked_cost: Decimal = ZERO
    moved: Decimal = ZERO
    moved_without_cost: Decimal = ZERO
    cost_missing: Decimal = ZERO
    moved_out: bool = False


def _add_undated(tally: _Tally, number: str, row: tuple[Any, ...]) -> None:
    """Add a line with no usable service dates to its invoice's undated sale."""
    _, file_name, sheet, row_no, _, invoice_day, start, end, amount, customer, *_ = row
    sale = tally.undated.setdefault(number, Sale(number, customer))
    sale.amount += amount
    sale.refs.append((file_name, sheet, row_no))
    sale.first = min(sale.first or invoice_day, invoice_day)
    sale.last = max(sale.last or invoice_day, invoice_day)
    sale.note = "service end is before its start" if start and end else "no service dates"


def _tally_line(tally: _Tally, row: tuple[Any, ...]) -> None:
    """Add one register line to the booked amounts, the recast and the schedule."""
    number = str(row[4]).strip()
    invoice_day, start, end, amount = row[5], row[6], row[7], row[8]
    month = month_of(invoice_day)
    ok = usable(start, end)
    ref = (row[1], row[2], row[3])
    recast_refs, booked_refs = tally.refs.setdefault(number, ([], []))
    if not ok and month not in tally.inside:
        return
    if month in tally.inside:
        booked_refs.append(ref)
        if not ok and (row[10] or tally.timing.nothing):
            tally.aside.amount += amount
            tally.aside.refs.append(ref)
            tally.aside_numbers.add(number)
        elif not ok:
            _add_undated(tally, number, row)
        tally.booked[month] = tally.booked.get(month, ZERO) + amount
        tally.counts.setdefault(month, (Counter(), Counter()))[1][ref[:2]] += 1
        tally.schedule.setdefault(number, [ZERO, ZERO])[1] += amount
    shares = (
        recognised(tally.timing.value, amount, invoice_day, start, end) if ok else {month: amount}
    )
    if tally.inside.intersection(shares):
        recast_refs.append(ref)
    if ok:
        _tally_cost(tally, row, shares)
    for key, share in shares.items():
        if key not in tally.inside:
            continue
        tally.recast[key] = tally.recast.get(key, ZERO) + share
        tally.counts.setdefault(key, (Counter(), Counter()))[0][ref[:2]] += 1
        tally.schedule.setdefault(number, [ZERO, ZERO])[0] += share
        if ok:
            tally.notes.setdefault(number, set()).add(_service_note(tally.timing, start, end))


def _tally_cost(tally: _Tally, row: tuple[Any, ...], shares: dict[str, Decimal]) -> None:
    """Add the line's revenue moved in or out of the period, and its matched purchase cost spread
    the same way, against the period the purchase was invoiced in."""
    billed, start, end, amount = row[5], row[6], row[7], row[8]
    booked = amount if month_of(billed) in tally.inside else ZERO
    moved = abs(sum((v for k, v in shares.items() if k in tally.inside), ZERO) - booked)
    if not moved:
        return
    tally.moved += moved
    tally.moved_out |= bool(booked) and max(shares) > max(tally.inside)
    matched = tally.costs.get((row[0], row[2], row[3]))
    if matched is None:
        tally.moved_without_cost += moved
        if row[11] not in OWN:
            tally.cost_missing += moved
        return
    cost, purchased = matched
    spread_cost = recognised(tally.timing.value, cost, billed, start, end)
    tally.recast_cost += sum((v for k, v in spread_cost.items() if k in tally.inside), ZERO)
    if month_of(purchased) in tally.inside:
        tally.booked_cost += cost


def _cost_line(period: str, tally: _Tally) -> dict[str, Any]:
    share = (tally.moved_without_cost * 100 / tally.moved).quantize(Decimal("0.1"), ROUND_HALF_UP)
    note = (
        f"{share}% of the revenue moved has no matched purchase, so no cost is moved for it "
        "(right for own services; for resale the EBITDA effect is wrong by its cost)"
        if tally.moved_without_cost
        else "every sales line moved has a matched purchase"
    )
    note = f"purchase cost of the lines moved; {note}"
    source = "sales_purchase_match: purchases matched by Purchase Id or the sales invoice they name"
    return make_line(
        "cost", period, tally.recast_cost, tally.booked_cost, source, source, note=note
    )


def _not_known_line(period: str, tally: _Tally) -> dict[str, Any] | None:
    """How much of the revenue moved needs a purchase cost and has none, or None when that is a
    small share."""
    if tally.cost_missing <= tally.moved * UNMATCHED_SHARE:
        return None
    share = (tally.cost_missing * 100 / tally.moved).quantize(Decimal("0.1"), ROUND_HALF_UP)
    note = (
        f"{rupees(tally.cost_missing)} of the {rupees(tally.moved)} of revenue moved ({share}%) "
        "has no purchase cost and is not classed as an own service (`fin map products`), so the "
        "EBITDA effect is not known"
    )
    return make_line(
        COST_NOT_KNOWN,
        period,
        tally.cost_missing,
        None,
        None,
        None,
        kind="not_reconciled",
        note=note,
    )


def _first_year_note(con: duckdb.DuckDBPyConnection, year: Period, tally: _Tally) -> str | None:
    """What the recast of the register's first year lacks, or None: the year before has a register
    (`register_opening_years`), or no revenue moved out of this one."""
    opening = con.execute(
        "SELECT 1 FROM register_opening_years WHERE period = ?", [year.label]
    ).fetchone()
    if not tally.moved_out or opening is None:
        return None
    return (
        f"not comparable: no sales register before {year.start}, so revenue billed earlier and "
        f"earned in {year.label} is missing; the recast revenue is understated and the reduction "
        "overstated until the register of the year before is loaded"
    )


def _service_note(timing: Timing, start: date, end: date) -> str:
    if timing.nothing:
        return f"recognised on invoice date; service {start} to {end}"
    slices = "annual slices of " if timing.value != "service_days" else ""
    return f"{slices}service {start} to {end}"


def _month_lines(months: list[str], tally: _Tally) -> list[dict[str, Any]]:
    return [
        make_line(
            "month",
            month,
            tally.recast.get(month, ZERO),
            tally.booked.get(month, ZERO),
            count_text(tally.counts[month][0]),
            count_text(tally.counts[month][1]),
        )
        for month in months
        if month in tally.recast or month in tally.booked
    ]


def _schedule_lines(tally: _Tally) -> list[dict[str, Any]]:
    lines = []
    for number in sorted(tally.schedule):
        left, right = tally.schedule[number]
        if left != right:
            note = "; ".join(sorted(tally.notes.get(number, ()))) or None
            recast_refs, booked_refs = tally.refs[number]
            lines.append(
                make_line(
                    "schedule",
                    number,
                    left,
                    right,
                    rows_text(recast_refs),
                    rows_text(booked_refs),
                    note=note,
                )
            )
    return lines


def _undated_lines(
    con: duckdb.DuckDBPyConnection, engagement_id: int, tally: _Tally
) -> list[dict[str, Any]]:
    contracts = _contract_notes(con, engagement_id) if tally.undated else {}
    lines = []
    for number in sorted(tally.undated):
        sale = tally.undated[number]
        text = f"{sale.note}: recognised on the invoice date ({sale.first})"
        if contract := _contract_note(contracts, sale):
            text += f"; {contract}"
        if sale.customer:
            text += f"; customer {sale.customer}"
        lines.append(
            make_line(
                "invoice",
                number,
                sale.amount,
                None,
                rows_text(sale.refs),
                None,
                kind="undated",
                note=text,
            )
            | {"party": sale.customer, "line_date": sale.first}
        )
    return lines


def compute(
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    period: str,
    timing: Timing,
) -> Computed:
    """The recast of the period under the engagement's revenue timing rule (`fin.reconcile.timing`),
    which its period line names. E863 for a period that is not an annual period of the engagement
    or when no sales register line is loaded."""
    engagement_id = engagement["engagement_id"]
    if period not in engagement["periods"].split(","):
        raise RecastCannotRun(
            f"{period} is not an annual period of {company}'s open engagement "
            f"({engagement['periods']}); the stub is not recast; nothing recorded"
        )
    rows = _lines(con, engagement_id)
    if not rows:
        raise RecastCannotRun(
            f"{company}: no loaded sales register line to recast (`fin ingest {company} <file> "
            "--kind registers`); nothing recorded"
        )
    year = stored(con)[period]
    months = months_of(year)
    tally = _Tally(set(months), timing, costs=matched_costs(con))
    dated = any(usable(row[6], row[7]) for row in rows)
    for row in rows:
        _tally_line(tally, row)
    first_file = min(r[0] for r in rows)
    recast_refs = [ref for pair in tally.refs.values() for ref in pair[0]]
    booked_refs = [ref for pair in tally.refs.values() for ref in pair[1]]
    note = timing.nothing or timing.text
    if not dated:
        note = NO_SERVICE_DATES
    elif first := _first_year_note(con, year, tally):
        note += f"; {first}"
    lines = [
        make_line(
            "period",
            period,
            sum(tally.recast.values(), ZERO),
            sum(tally.booked.values(), ZERO) if booked_refs else None,
            rows_text(recast_refs),
            rows_text(booked_refs),
            note=note,
        )
    ]
    if not dated:
        return Computed(lines, first_file, None)
    if tally.moved:
        lines.append(_cost_line(period, tally))
        if line := _not_known_line(period, tally):
            lines.append(line)
    lines += _month_lines(months, tally)
    lines += _schedule_lines(tally)
    if tally.aside_numbers:
        why = tally.timing.text if tally.timing.nothing else "their products are classed as goods"
        lines.append(
            make_line(
                "coverage", tally.aside.key, tally.aside.amount, None,
                rows_text(tally.aside.refs), None, kind="not_reconciled",
                note=f"{len(tally.aside_numbers)} sales invoices without service dates, "
                f"{rupees(tally.aside.amount)}, recognised on the invoice date: {why}",
            )
        )  # fmt: skip
    lines += _undated_lines(con, engagement_id, tally)
    return Computed(lines, first_file, None)


def current_hash(
    con: duckdb.DuckDBPyConnection,
    root: Path | None,
    company: str,
    engagement: dict[str, Any],
    period: str,
) -> str | None:
    """The hash of what the recast compares now, under the revenue timing rule in force now (None
    when it cannot run now): a changed rule makes the last run stale."""
    timing = timing_of(root, company, engagement["engagement_id"])

    def now() -> str | None:
        try:
            computed = compute(con, company, engagement, period, timing)
            return input_hash(computed, values.query_threshold(con))
        except RecastCannotRun:
            return None

    key = ("recast", company, period, repr(timing), repr(sorted(engagement.items())))
    return remembered(con, key, now)


AdjustmentRow = tuple[int, str, Effect, str | None, bool]


def adjustment_rows(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str
) -> list[AdjustmentRow]:
    """The period's standalone recast adjustments (the scope `fin recast run` proposes in), each
    with its revenue and cost effects. The
    last field says whether `fin recast run` made it (`recast_recon_id` is set, which no command
    option can set): only those may be replaced by a later run."""
    return [
        (a, s, (Decimal(revenue), Decimal(cost)), r, made is not None)
        for a, s, revenue, cost, r, made in con.execute(
            "SELECT adj_id, status, revenue_effect, cost_effect, reason, recast_recon_id "
            "FROM adjustments WHERE engagement_id = ? AND period = ? AND category = ? "
            "AND scope = 'standalone' ORDER BY adj_id",
            [engagement_id, period, CATEGORY],
        ).fetchall()
    ]


def total(rows: list[AdjustmentRow], *statuses: str) -> Effect:
    """The revenue and cost effects of the adjustments in these statuses, added up."""
    effects = [effect for _, status, effect, _, _ in rows if status in statuses]
    return sum((r for r, _ in effects), ZERO), sum((c for _, c in effects), ZERO)


def less(one: Effect, other: Effect) -> Effect:
    return one[0] - other[0], one[1] - other[1]


def covered(rows: list[AdjustmentRow], effect: Effect) -> bool:
    """The period's effect has a proposed or decided recast adjustment: proposed and accepted
    ones add up to it, or the user rejected an adjustment for the whole effect or for what accepted
    ones leave of it (a rejection that fin replaced as stale does not count)."""
    if total(rows, "accepted", "proposed") == effect:
        return True
    return any(
        status == "rejected"
        and rejected in (effect, less(effect, total(rows, "accepted")))
        and not (reason or "").startswith(SUPERSEDED)
        for _, status, rejected, reason, _ in rows
    )

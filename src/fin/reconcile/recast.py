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
- month: the same per month of the period; a roll-up, listed;
- schedule: per invoice number whose recast and booked amounts in the period differ; a roll-up,
  listed. The differences of these lines add up to the period's;
- each period and schedule side names the register rows (file sheet!row) it adds up;
- invoice, kind undated: a sales invoice with no usable service dates. Its amount is recognised on
  the invoice date. At or above the threshold it needs a query (`fin query raise --items`); below
  it, it is listed. The note names a contract Claude read for the customer or invoice, as evidence
  only.

Contracts are never the source of the schedule: fin only shows them beside a line.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import RecastCannotRun
from fin.db.conn import remembered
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
from fin.reconcile.timing import Timing, recognised, timing_of

NAME = "service_recast"
CATEGORY = "recast"
SUPERSEDED = "superseded by recast run"
Ref = tuple[str, str, int]
_Contracts = dict[tuple[str | None, str | None], list[tuple[int, str]]]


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
    return con.execute(
        'SELECT f.file_id, f.file_name, r.sheet, r."row", r.invoice_no, r.invoice_date, '
        "r.service_start, r.service_end, r.amount_inr, r.customer "
        "FROM register_lines r JOIN source_files f USING (file_id) WHERE f.engagement_id = ? "
        "AND f.kind = 'registers' AND f.status = 'loaded' AND r.kind = 'sales' "
        'ORDER BY f.file_id, r.sheet, r."row"',
        [engagement_id],
    ).fetchall()


def has_lines(con: duckdb.DuckDBPyConnection, engagement_id: int) -> bool:
    return bool(_lines(con, engagement_id))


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
    counts: dict[str, list[int]] = field(default_factory=dict)
    schedule: dict[str, list[Decimal]] = field(default_factory=dict)
    refs: dict[str, tuple[list[Ref], list[Ref]]] = field(default_factory=dict)
    notes: dict[str, set[str]] = field(default_factory=dict)
    undated: dict[str, Sale] = field(default_factory=dict)


def _add_undated(tally: _Tally, number: str, row: tuple[Any, ...]) -> None:
    """Add a line with no usable service dates to its invoice's undated sale."""
    _, file_name, sheet, row_no, _, invoice_day, start, end, amount, customer = row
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
    if month in tally.inside:
        booked_refs.append(ref)
        if not ok:
            _add_undated(tally, number, row)
        tally.booked[month] = tally.booked.get(month, ZERO) + amount
        tally.counts.setdefault(month, [0, 0])[1] += 1
        tally.schedule.setdefault(number, [ZERO, ZERO])[1] += amount
    shares = (
        recognised(tally.timing.value, amount, invoice_day, start, end) if ok else {month: amount}
    )
    if tally.inside.intersection(shares):
        recast_refs.append(ref)
    for key, share in shares.items():
        if key not in tally.inside:
            continue
        tally.recast[key] = tally.recast.get(key, ZERO) + share
        tally.counts.setdefault(key, [0, 0])[0] += 1
        tally.schedule.setdefault(number, [ZERO, ZERO])[0] += share
        if ok:
            tally.notes.setdefault(number, set()).add(_service_note(tally.timing, start, end))


def _service_note(timing: Timing, start: date, end: date) -> str:
    if timing.nothing:
        return f"recognised on invoice date; service {start} to {end}"
    slices = "annual slices of " if timing.value != "service_days" else ""
    return f"{slices}service {start} to {end}"


def _month_lines(
    months: list[str], tally: _Tally, sources: tuple[Any, Any]
) -> list[dict[str, Any]]:
    return [
        make_line(
            "month",
            month,
            tally.recast.get(month, ZERO),
            tally.booked.get(month, ZERO),
            count_text(*sources, tally.counts[month][0]),
            count_text(*sources, tally.counts[month][1]),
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
    months = months_of(stored(con)[period])
    tally = _Tally(set(months), timing)
    for row in rows:
        _tally_line(tally, row)
    first_file, sources = min(r[0] for r in rows), (rows[0][1], rows[0][2])
    recast_refs = [ref for pair in tally.refs.values() for ref in pair[0]]
    booked_refs = [ref for pair in tally.refs.values() for ref in pair[1]]
    lines = [
        make_line(
            "period",
            period,
            sum(tally.recast.values(), ZERO),
            sum(tally.booked.values(), ZERO) if booked_refs else None,
            rows_text(recast_refs),
            rows_text(booked_refs),
            note=timing.nothing or timing.text,
        )
    ]
    lines += _month_lines(months, tally, sources)
    lines += _schedule_lines(tally)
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


AdjustmentRow = tuple[int, str, Decimal, str | None, bool]


def adjustment_rows(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str
) -> list[AdjustmentRow]:
    """The period's standalone recast adjustments (the scope `fin recast run` proposes in). The
    last field says whether `fin recast run` made it (`recast_recon_id` is set, which no command
    option can set): only those may be replaced by a later run."""
    return [
        (a, s, Decimal(m), r, made is not None)
        for a, s, m, r, made in con.execute(
            "SELECT adj_id, status, amount, reason, recast_recon_id FROM adjustments "
            "WHERE engagement_id = ? AND period = ? AND category = ? AND scope = 'standalone' "
            "ORDER BY adj_id",
            [engagement_id, period, CATEGORY],
        ).fetchall()
    ]


def accepted_sum(rows: list[AdjustmentRow]) -> Decimal:
    return sum((m for _, s, m, _, _ in rows if s == "accepted"), ZERO)


def covered(rows: list[AdjustmentRow], difference: Decimal) -> bool:
    """The period's difference has a proposed or decided recast adjustment: proposed and accepted
    amounts add up to it, or the user rejected an adjustment for the whole difference or for what
    accepted ones leave of it (a rejection that fin replaced as stale does not count)."""
    accepted = accepted_sum(rows)
    live = accepted + sum((m for _, s, m, _, _ in rows if s == "proposed"), ZERO)
    if live == difference:
        return True
    return any(
        s == "rejected"
        and m in (difference, difference - accepted)
        and not (r or "").startswith(SUPERSEDED)
        for _, s, m, r, _ in rows
    )

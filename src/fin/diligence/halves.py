"""Revenue by fiscal half and the stub against the same months a year before (SPEC-22 item 6): the
recognised months the table macros of db/schema/diligence_halves.sql read.

The engagement's rule `revenue_timing` (`fin.reconcile.timing`, the one copy of the rule the recast
uses) recognises each sales line by month: a line with a usable service period under the rule, any
other on its invoice date. `fin.diligence.analyses` passes the months to `register_halves` (core,
pass-through and non-customer revenue per half, and by class, with growth against the same half a
year before), `halves_vs_year` (the halves against the year's revenue by invoice period) and
`stub_vs_prior` (the stub's months against the same months of the prior year, "not comparable"
with the months named when the loaded registers do not cover them). The stub is unaudited
management accounts and never annualised. Nothing here changes data.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.reconcile.base import ZERO, month_of
from fin.reconcile.recast import usable
from fin.reconcile.timing import Timing, recognised, timing_of

LINES = (
    "SELECT invoice_date, service_start, service_end, amount_inr, segment, class, provisional "
    "FROM sales_lines"
)


def recognised_months(con: duckdb.DuckDBPyConnection, timing: Timing) -> list[dict[str, Any]]:
    """The latest engagement's sales lines (`sales_lines`: the merged customer's segment) recognised
    by month under the rule, per segment and class, a proposed class marked provisional."""
    totals: dict[tuple[str, str, str, bool], Decimal] = {}
    for billed, start, end, amount, segment, klass, provisional in con.execute(LINES).fetchall():
        shares = (
            recognised(timing.value, amount, billed, start, end)
            if usable(start, end)
            else {month_of(billed): amount}
        )
        for month, share in shares.items():
            key = (month, segment, klass, provisional)
            totals[key] = totals.get(key, ZERO) + share
    return [
        {"month": m, "segment": s, "class": c, "provisional": p, "amount": a}
        for (m, s, c, p), a in sorted(totals.items())
    ]


def timing(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> Timing:
    """The latest engagement's `revenue_timing`. E712 when playbook.toml cannot be read."""
    row = con.execute("SELECT max(engagement_id) FROM engagement").fetchone()
    return timing_of(root, company, row[0] if row and row[0] else 0)

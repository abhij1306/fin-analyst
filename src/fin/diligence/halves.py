"""Revenue by fiscal half and the stub against the same months a year before (SPEC-22 item 6), for
`fin analytics`.

The engagement's rule `revenue_timing` (`fin.reconcile.timing`, the one copy of the rule the recast
uses) recognises each sales line by month: a line with a usable service period under the rule, any
other on its invoice date. The months are passed to the table macros in
db/schema/diligence_halves.sql, which add them up per half (`register_halves`: core, pass-through
and non-customer revenue, and by class, with growth against the same half a year before) and for the
stub (`stub_vs_prior`: the stub's months against the same months of the prior year, "not comparable"
with the months named when the loaded registers do not cover them). The stub is unaudited
management accounts and never annualised. Nothing here changes data.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.engagement import rupees
from fin.diligence.stub import UNAUDITED
from fin.reconcile.base import ZERO, month_of
from fin.reconcile.recast import usable
from fin.reconcile.timing import Timing, recognised, timing_of

HALVES = (
    "SELECT * FROM register_halves(CAST(? AS "
    "STRUCT(month VARCHAR, segment VARCHAR, class VARCHAR, provisional BOOLEAN, "
    "amount DECIMAL(38, 2))[]))"
)
STUB = (
    "SELECT * FROM stub_vs_prior(CAST(? AS "
    "STRUCT(month VARCHAR, segment VARCHAR, class VARCHAR, provisional BOOLEAN, "
    "amount DECIMAL(38, 2))[]))"
)
TIES = (
    "SELECT * FROM halves_vs_year(CAST(? AS "
    "STRUCT(month VARCHAR, segment VARCHAR, class VARCHAR, provisional BOOLEAN, "
    "amount DECIMAL(38, 2))[]))"
)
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


def collect(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> dict[str, Any]:
    """The halves and the stub comparison under the latest engagement's `revenue_timing`. E712
    when playbook.toml cannot be read."""
    row = con.execute("SELECT max(engagement_id) FROM engagement").fetchone()
    return figures(con, timing_of(root, company, row[0] if row and row[0] else 0))


def figures(con: duckdb.DuckDBPyConnection, timing: Timing) -> dict[str, Any]:
    """The halves and the stub comparison under the rule, which they name."""
    months = recognised_months(con, timing)
    return {
        "rule": timing.text,
        "halves": fetch_dicts(con, HALVES, [months]),
        "stub": fetch_dicts(con, STUB, [months]),
        "ties": fetch_dicts(con, TIES, [months]),
    }


def _pct(value: Any) -> str:
    return "-" if value is None else f"{value:.2%}"


def _halves(rows: list[dict[str, Any]], rule: str) -> list[str]:
    out = [f"revenue by fiscal half, recognised under {rule} (sales register, Amount in Rs):"]
    for r in rows:
        tag = "" if r["basis"] == "audited" else f" ({UNAUDITED})"
        what = r["segment"] if r["class"] == "all" else f"{r['segment']} class {r['class']}"
        against = (
            f", growth {_pct(r['growth'])} against {r['prior_label']} {rupees(r['prior_revenue'])}"
            if r["prior_label"]
            else ""
        )
        out.append(f"  {r['label']}{tag} {what}: {rupees(r['revenue'])}{against} [{r['evidence']}]")
    if not rows:
        out.append("  no fiscal half of the engagement has a sales register line")
    return out


def _ties(rows: list[dict[str, Any]]) -> list[str]:
    out = ["the two halves against the year's register revenue by invoice period (timing):"]
    for r in rows:
        out.append(
            f"  {r['period']} {r['segment']}: halves {rupees(r['halves'])}, invoiced "
            f"{rupees(r['invoiced'])}, difference {rupees(r['difference'])}"
        )
    return out


def _stub(rows: list[dict[str, Any]], rule: str) -> list[str]:
    if not rows:
        return ["stub against the same months a year before: no stub in the engagement"]
    first = rows[0]
    out = [
        f"stub {first['stub']} ({first['stub_start']} to {first['stub_end']}, {UNAUDITED}, never "
        f"annualised) against the same months a year before ({first['prior_start']} to "
        f"{first['prior_end']}), recognised under {rule}:"
    ]
    if not first["comparable"]:
        out.append(
            f"  not comparable: the loaded registers do not cover {first['months_not_covered']}"
        )
    for r in rows:
        prior = (
            f"against {rupees(r['prior_revenue'])}, growth {_pct(r['growth'])}"
            if r["comparable"]
            else "no prior figure"
        )
        out.append(f"  {r['segment']}: {rupees(r['stub_revenue'])} {prior}")
    return out


def format_lines(data: dict[str, Any]) -> list[str]:
    return [
        *_halves(data["halves"], data["rule"]),
        *_ties(data["ties"]),
        *_stub(data["stub"], data["rule"]),
    ]

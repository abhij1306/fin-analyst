"""Revenue by class and the retention bases (SPEC-22 items 3 and 4), for `fin analytics`.

SQL on the views and table macros in db/schema/diligence_retention.sql, on the latest engagement's
sales register. Two playbook rules feed the macros: `size_bands` (the customer size band basis)
and `late_billing_months` (how long after a year end a lost customer can still be billed, and when
a run-rate is settled); every output names each rule's value and where it came from. Nothing here
changes data.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.engagement import rupees
from fin.playbook.resolve import Resolved, resolve
from fin.playbook.store import load

BANDS = "size_bands"
LATE = "late_billing_months"
BASES = {
    "customer": "customer (core, audited)",
    "recurring": "recurring revenue (products classed recurring)",
    "customer_product": "customer and product",
    "product_line": "product line",
    "size_band": "customer size band (by the prior year's revenue)",
}


def rules(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> dict[str, Resolved]:
    """`size_bands` and `late_billing_months` for the latest engagement. E712 when
    playbook.toml cannot be read."""
    row = con.execute("SELECT max(engagement_id) FROM engagement").fetchone()
    engagement = None if row is None else row[0]
    entries = load(root).entries
    return {name: resolve(entries, name, company, engagement) for name in (BANDS, LATE)}


def collect(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> dict[str, Any]:
    """Revenue by class, the retention bases, the retention bridge and the run-rate."""
    found = rules(con, root, company)
    limits, months = found[BANDS].value, found[LATE].value
    bands = [str(b) for b in limits] if isinstance(limits, tuple) else []
    late = months if isinstance(months, int) else 0
    return {
        "rules": {name: _rule(r) for name, r in found.items()},
        "by_class": fetch_dicts(con, "SELECT * FROM revenue_by_class"),
        "bases": fetch_dicts(
            con, "SELECT * FROM retention_bases(CAST(? AS DECIMAL(38, 2)[]))", [bands]
        ),
        "bridge": fetch_dicts(con, "SELECT * FROM retention_bridge(?)", [late]),
        "run_rate": fetch_dicts(con, "SELECT * FROM run_rate(?)", [late]),
    }


def _pct(value: Any) -> str:
    return "-" if value is None else f"{value:.2%}"


def _rule(found: Resolved) -> str:
    return f"{found.rule} = {found.shown} ({found.source})"


def _by_class(rows: list[dict[str, Any]]) -> list[str]:
    out = ["revenue by class (a proposed class is provisional until the user confirms it):"]
    for r in rows:
        growth = "" if r["prior_period"] is None else f", growth {_pct(r['growth'])}"
        flag = f" (provisional {rupees(r['provisional_revenue'])})" if r["provisional"] else ""
        out.append(
            f"  {r['period']} {r['basis']} {r['segment']} {r['class']}: {rupees(r['revenue'])}, "
            f"{_pct(r['share'])} of the segment{growth}{flag}"
        )
    if any(r["class"] == "unmapped" for r in rows):
        out.append("  products without a class are 'unmapped': `fin map products <co>`")
    return out


def _bases(rows: list[dict[str, Any]], bands: str) -> list[str]:
    out = [f"retention by basis against the previous year ({bands}):"]
    for r in rows:
        part = f" {r['slice']}" if r["slice"] else ""
        flag = (
            f"; {r['provisional_lines']} lines on a proposed class"
            if r["provisional_lines"]
            else ""
        )
        out.append(
            f"  {r['period']} {BASES.get(r['basis'], r['basis'])}{part}: net "
            f"{_pct(r['net_retention'])}, gross {_pct(r['gross_retention'])}, logo "
            f"{_pct(r['logo_retention'])} ({r['retained_units']} of {r['prior_units']} kept, "
            f"{r['new_units']} new){flag}"
        )
    if not rows:
        out.append("  no period with a previous annual period in the engagement")
    return out


def _bridge(rows: list[dict[str, Any]], late: str) -> list[str]:
    out = [f"retention bridge of core customers ({late}):"]
    for r in rows:
        settled = "settled" if r["rebilled_settled"] else "not settled: the register ends earlier"
        out += [
            f"  {r['period']} vs {r['prior_period']}: prior {rupees(r['prior_revenue'])}; lost "
            f"{r['lost_customers']} customers {rupees(r['lost_revenue'])}, of which billed late "
            f"{rupees(r['lost_rebilled'])} ({_pct(r['lost_rebilled_share'])}, {settled})",
            f"    contraction {rupees(r['contraction'])}: product dropped "
            f"{rupees(r['contraction_product_dropped'])}, volume "
            f"{rupees(r['contraction_volume'])}, price {rupees(r['contraction_price'])}, "
            f"unexplained {rupees(r['contraction_unexplained'])}, less product added "
            f"{rupees(r['contraction_offset_product_added'])}",
            f"    expansion {rupees(r['expansion'])}; returning {r['returning_customers']} "
            f"customers {rupees(r['returning_revenue'])}; new {r['new_customers']} customers "
            f"{rupees(r['new_revenue'])}; current {rupees(r['current_revenue'])}",
        ]
    return out


def _run_rate(rows: list[dict[str, Any]], late: str) -> list[str]:
    out = [
        "recurring run-rate at each period end (contracts in force, annualised by contract days; "
        f"{late}):"
    ]
    for r in rows:
        if r["note"]:
            out.append(f"  {r['period']} at {r['as_at']}: {r['note']}")
            continue
        settled = "settled" if r["settled"] else "not settled: lines may still be billed late"
        flag = f", {r['provisional_lines']} on a proposed class" if r["provisional_lines"] else ""
        out.append(
            f"  {r['period']} at {r['as_at']}: {rupees(r['run_rate'])} from {r['lines']} lines"
            f"{flag} ({settled})"
        )
    missing = next((r["lines_without_contract"] for r in rows if r["lines_without_contract"]), 0)
    if missing:
        out.append(f"  {missing} recurring lines have no contract dates and are left out")
    return out


def format_lines(data: dict[str, Any]) -> list[str]:
    found = data["rules"]
    return [
        *_by_class(data["by_class"]),
        *_bases(data["bases"], found[BANDS]),
        *_bridge(data["bridge"], found[LATE]),
        *_run_rate(data["run_rate"], found[LATE]),
    ]

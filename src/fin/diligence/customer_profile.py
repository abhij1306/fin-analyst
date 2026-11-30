"""Concentration depth, the top customer trail and the customer profile (SPEC-22 items 7 and 9),
for `fin analytics`.

SQL on the views and table macros in db/schema/diligence_analytics.sql and customer_profile.sql,
on the latest engagement's sales register: `customer_concentration` (top 1 to 300, merged
customers) and `group_concentration` (confirmed groups), `concentration_of(true, false)` (as if
the waiting merges were confirmed, shown beside the figures until the user decides),
`top_customer_trail` and `customer_profile(bands)`. The playbook rule `size_bands` feeds the
profile and is named with its source. Customers and groups are tokens. Nothing here changes data.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence import retention
from fin.diligence.engagement import rupees

TOPS = (1, 5, 10, 20, 100, 300)
WAITING = """
SELECT (SELECT count(*) FROM customer_merges WHERE status = 'proposed') AS merges,
    (SELECT count(*) FROM customer_groups WHERE status = 'proposed') AS groups
"""
DIMENSIONS = {
    "size_band": "by size band",
    "tenure": "by tenure (years billed among the loaded years up to this one)",
    "product_lines": "by product lines bought",
    "cross_sell": "cross-sell",
    "location": "by invoice location",
}


def collect(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> dict[str, Any]:
    """The depth views, the trail, the profile and what waits for the user."""
    bands_rule = retention.rules(con, root, company)[retention.BANDS]
    limits = bands_rule.value
    bands = [str(b) for b in limits] if isinstance(limits, tuple) else []
    waiting = fetch_dicts(con, WAITING)[0]
    return {
        "rule": f"{bands_rule.rule} = {bands_rule.shown} ({bands_rule.source})",
        "waiting": waiting,
        "customers": fetch_dicts(
            con, "SELECT * FROM customer_concentration ORDER BY period, segment"
        ),
        "groups": fetch_dicts(con, "SELECT * FROM group_concentration ORDER BY period, segment"),
        "if_merged": (
            fetch_dicts(con, "SELECT * FROM concentration_of(true, false) ORDER BY period, segment")
            if waiting["merges"]
            else []
        ),
        "trail": fetch_dicts(con, "SELECT * FROM top_customer_trail"),
        "profile": fetch_dicts(
            con, "SELECT * FROM customer_profile(CAST(? AS DECIMAL(38, 2)[]))", [bands]
        ),
    }


def _pct(value: Any) -> str:
    return "-" if value is None else f"{value:.2%}"


def _depth(r: dict[str, Any], unit: str) -> str:
    tops = ", ".join(f"top {n} {_pct(r[f'top{n}_share'])}" for n in TOPS)
    return (
        f"  {r['period']} {r['segment']}: {r['customers']} {unit}, {rupees(r['revenue'])}; {tops} "
        f"[{r['class']}]"
    )


def _concentration(data: dict[str, Any]) -> list[str]:
    out = ["concentration depth (share of the segment's revenue; confirmed merges applied):"]
    out += [_depth(r, "customers") for r in data["customers"]]
    if data["if_merged"]:
        out.append(
            f"  if the {data['waiting']['merges']} waiting merges were confirmed (inference, "
            "not decided):"
        )
        out += [_depth(r, "customers") for r in data["if_merged"]]
    out.append("on a group basis (confirmed groups; a customer with none stands alone):")
    out += [_depth(r, "groups and customers") for r in data["groups"]]
    return out


def _trail(rows: list[dict[str, Any]]) -> list[str]:
    out = [
        "top customer trail (each year's top 10 core customers and their rank in every year"
        + (f"; {rows[0]['class']}):" if rows else "):")
    ]
    by_customer: dict[str, list[str]] = {}
    for r in rows:
        place = f"#{r['rank']} {rupees(r['revenue'])}" if r["rank"] else "not billed"
        mark = f" ({r['mark']})" if r["mark"] else ""
        by_customer.setdefault(r["customer"], []).append(f"{r['period']} {place}{mark}")
    out += [f"  {customer}: {'; '.join(years)}" for customer, years in by_customer.items()]
    if not rows:
        out.append("  no annual period with core revenue")
    return out


def _profile(rows: list[dict[str, Any]], rule: str) -> list[str]:
    out = [f"customer profile (core, annual periods; {rule}):"]
    for r in rows:
        censored = (
            f", {r['left_censored']} billed in the first loaded year (tenure may be longer)"
            if r["left_censored"]
            else ""
        )
        out.append(
            f"  {r['period']} {DIMENSIONS[r['dimension']]} {r['bucket']}: {r['customers']} "
            f"customers ({_pct(r['customer_share'])}), {rupees(r['revenue'])} "
            f"({_pct(r['revenue_share'])}){censored} [{r['class']}]"
        )
    if not rows:
        out.append("  no annual period with core revenue")
    elif not any(r["dimension"] == "size_band" for r in rows):
        out.append("  no size bands: the rule size_bands has no limits")
    return out


def format_lines(data: dict[str, Any]) -> list[str]:
    waiting = data["waiting"]
    out = []
    if waiting["merges"] or waiting["groups"]:
        out.append(
            f"waiting for the user: {waiting['merges']} customer merges, {waiting['groups']} "
            "customer groups (`fin review list <co> --merges` or `--groups`)"
        )
    return [
        *out,
        *_concentration(data),
        *_trail(data["trail"]),
        *_profile(data["profile"], data["rule"]),
    ]

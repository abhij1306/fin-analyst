"""The named margins (SPEC-22 item 5), for `fin analytics`.

Every margin fin shows is named from one list (`NAMES`), so revenue less materials is never called
gross margin. The figures are SQL (db/schema/diligence_margins.sql): `margin_by` gives the
transaction margin (core sales matched to their purchases by Purchase Id, and the coverage) per
year, segment and product line; `margin_bridge` sets the four margins side by side per period,
each with its source, a note when an input is missing (the margin is then empty, never 0) and its
evidence class. Nothing here changes data.
"""

from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.engagement import rupees

NAMES = {
    "transaction_margin": "Transaction margin (matched sales less their purchases)",
    "ledger_material_margin": (
        "Ledger material margin (revenue ledgers less material and stock ledgers)"
    ),
    "gross_margin": "Gross margin (as the statements define it)",
    "reported_ebitda": "Reported EBITDA",
}


def label(name: str) -> str:
    """The name every output gives the margin."""
    return NAMES[name]


def collect(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """`margin_by` and `margin_bridge` of the latest engagement."""
    return {
        "by": fetch_dicts(con, "SELECT * FROM margin_by"),
        "bridge": fetch_dicts(con, "SELECT * FROM margin_bridge"),
    }


def _pct(value: Any) -> str:
    return "-" if value is None else f"{value:.2%}"


def _by(rows: list[dict[str, Any]]) -> list[str]:
    out = [
        f"{label('transaction_margin')} by year, segment and product line (sales register lines "
        "matched to purchase register lines by Purchase Id):"
    ]
    for r in rows:
        what = r["segment"] if r["level"] == "segment" else f"{r['segment']} {r['product_line']}"
        tag = "" if r["basis"] == "audited" else " (unaudited)"
        margin = (
            "no line matched"
            if r["matched_cost"] is None
            else f"margin {rupees(r['transaction_margin'])} "
            f"({_pct(r['transaction_margin_share'])} of matched sales)"
        )
        out.append(
            f"  {r['period']}{tag} {what}: sales {rupees(r['revenue'])}, matched "
            f"{rupees(r['matched_revenue'])} (coverage {_pct(r['coverage'])}), {margin}"
        )
    return out


def _bridge(rows: list[dict[str, Any]]) -> list[str]:
    out = ["margin bridge (each margin as named; a missing input leaves it empty, never 0):"]
    for r in rows:
        tag = "" if r["basis"] == "audited" else " (unaudited)"
        head = f"  {r['period']}{tag} {label(r['name'])}"
        if r["margin"] is None:
            out.append(f"{head}: not known: {r['note']} ({r['class']})")
            continue
        out.append(
            f"{head}: revenue {rupees(r['revenue'])}, less {rupees(r['cost'])}, margin "
            f"{rupees(r['margin'])} ({_pct(r['margin_share'])} of revenue); {r['source']} "
            f"({r['class']})"
        )
    return out


def format_lines(data: dict[str, Any]) -> list[str]:
    return [*_by(data["by"]), *_bridge(data["bridge"])]

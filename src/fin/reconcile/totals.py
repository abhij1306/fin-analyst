"""The totals beside a reconciliation's result, with the difference as a percentage of the larger
side (owner decision 12b, 2026-11-30: "within 0.7%").

One rule for every reconciliation: over its detail lines (`base.DETAIL_LEVELS`) in rupees (a line in
another currency, an fx line, a rupee restatement of a matched line, and the line that adds up the
smaller differences again, `store.TOTAL`, are left out), each side's
total adds the lines' amounts without their signs, and the differences total adds the lines'
differences without their signs. The percentage is the differences total over the larger side's
total, so a large difference on one line is not hidden by others in the other direction. A line that
compares nothing (not_reconciled: a figure is missing) is left out of the totals and counted, never
added as 0: the percentage then covers only the lines compared, and says how many it leaves out.
It is computed here and printed as is; it changes nothing that is queried: the per-line query
threshold stays the only rule.
"""

from decimal import Decimal
from typing import Any

from fin.diligence.engagement import rupees
from fin.reconcile.base import DETAIL_LEVELS, ZERO
from fin.reconcile.store import TOTAL

TENTH = Decimal("0.1")


def totals(lines: list[dict[str, Any]], *, every: bool = False) -> dict[str, Any] | None:
    """{"left", "right", "differences", "percent", "left_out"} of the lines (every line with
    `every`: the account lines of tb_vs_statements); None when no line has an amount on either
    side. `left_out` counts the lines that compare nothing (no difference: a figure is missing),
    which are not in the totals. percent is None when both sides total zero or nothing compared."""
    shown = [
        x for x in lines
        if (every or x["level"] in DETAIL_LEVELS) and x["kind"] != "fx" and x.get("key") != TOTAL
        and (x.get("currency") or "INR") == "INR"
        and (x["left_amount"] is not None or x["right_amount"] is not None)
    ]  # fmt: skip
    if not shown:
        return None
    left_out = sum(1 for x in shown if x["difference"] is None)
    shown = [x for x in shown if x["difference"] is not None]
    left = sum((abs(x["left_amount"]) for x in shown if x["left_amount"] is not None), ZERO)
    right = sum((abs(x["right_amount"]) for x in shown if x["right_amount"] is not None), ZERO)
    differences = sum(
        (abs(x["difference"]) for x in shown if x["kind"] != "matched" and x["difference"]), ZERO
    )
    larger = max(left, right)
    percent = (differences * 100 / larger).quantize(TENTH) if larger else None
    return {
        "left": left, "right": right, "differences": differences, "percent": percent,
        "left_out": left_out,
    }  # fmt: skip


def percent_text(percent: Decimal | None) -> str:
    """'within 0.7% of the larger side' (or that the differences exceed it, or nothing compared)."""
    if percent is None:
        return "no percentage: nothing compared"
    if percent > 100:
        return "the differences exceed the larger side"
    return f"within {percent}% of the larger side"


def totals_text(
    lines: list[dict[str, Any]], names: tuple[str, str], *, every: bool = False
) -> str | None:
    """'totals: register ₹.., books ₹..; differences ₹.. (within 0.7% of the larger side)'."""
    t = totals(lines, every=every)
    if t is None:
        return None
    out = (
        f"totals (rupee lines, amounts without their signs): {names[0]} {rupees(t['left'])}, "
        f"{names[1]} {rupees(t['right'])}; differences {rupees(t['differences'])} "
        f"({percent_text(t['percent'])})"
    )
    if t["left_out"]:
        out += f"; {t['left_out']} lines not compared (a figure is missing) are not in these totals"
    return out

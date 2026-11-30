"""The totals beside a reconciliation's result, with the difference as a percentage of the larger
side (owner decision 12b, 2026-11-30: "within 0.7%").

One rule for every reconciliation: over its detail lines (`base.DETAIL_LEVELS`) in rupees (a line in
another currency and an fx line, a rupee restatement of a matched line, are left out), each side's
total adds the lines' amounts without their signs, and the differences total adds the lines'
differences without their signs. The percentage is the differences total over the larger side's
total, so a large difference on one line is not hidden by others in the other direction. It is
computed here and printed as is; it changes nothing that is queried: the per-line query threshold
stays the only rule.
"""

from decimal import Decimal
from typing import Any

from fin.diligence.engagement import rupees
from fin.reconcile.base import DETAIL_LEVELS, ZERO

TENTH = Decimal("0.1")


def totals(lines: list[dict[str, Any]], *, every: bool = False) -> dict[str, Any] | None:
    """{"left", "right", "differences", "percent"} of the lines (every line with `every`: the
    account lines of tb_vs_statements); None when no line has an amount on either side. percent is
    None when both sides total zero."""
    shown = [
        x for x in lines
        if (every or x["level"] in DETAIL_LEVELS) and x["kind"] != "fx"
        and (x.get("currency") or "INR") == "INR"
        and (x["left_amount"] is not None or x["right_amount"] is not None)
    ]  # fmt: skip
    if not shown:
        return None
    left = sum((abs(x["left_amount"]) for x in shown if x["left_amount"] is not None), ZERO)
    right = sum((abs(x["right_amount"]) for x in shown if x["right_amount"] is not None), ZERO)
    differences = sum(
        (abs(x["difference"]) for x in shown if x["kind"] != "matched" and x["difference"]), ZERO
    )
    larger = max(left, right)
    percent = (differences * 100 / larger).quantize(TENTH) if larger else None
    return {"left": left, "right": right, "differences": differences, "percent": percent}


def percent_text(percent: Decimal | None) -> str:
    """'within 0.7%' (or 'no amount on either side')."""
    return "no amount on either side" if percent is None else f"within {percent}%"


def totals_text(
    lines: list[dict[str, Any]], names: tuple[str, str], *, every: bool = False
) -> str | None:
    """'totals: register ₹.., books ₹..; differences ₹.. (within 0.7% of the larger side)'."""
    t = totals(lines, every=every)
    if t is None:
        return None
    return (
        f"totals (rupee lines, amounts without their signs): {names[0]} {rupees(t['left'])}, "
        f"{names[1]} {rupees(t['right'])}; differences {rupees(t['differences'])} "
        f"({percent_text(t['percent'])} of the larger side)"
    )

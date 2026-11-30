"""The Engagement screen's information requests and headcount cards (SPEC-22 items 14 and 15),
read with `fin.diligence.requests` and `fin.diligence.headcount`. A card that cannot be read
says why (the error's code and message) instead of a figure."""

from typing import Any

from fin.audit.errors import FinError
from fin.audit.logger import Run
from fin.claims import store as claims
from fin.diligence import headcount, requests
from fin.diligence.engagement import rupees
from fin.wording import on_screen


def _requests(run: Run, company: str) -> dict[str, Any]:
    try:
        result = requests.request_list(run, company)
    except FinError as error:
        return {"error": f"{error.code}: {on_screen(error.message)}", "items": []}
    return {"list": result["list"], "items": result["items"]}


def _top(row: dict[str, Any]) -> dict[str, Any]:
    share = row["ctc_share"]
    return {
        **row,
        "ctc": rupees(row["ctc"]),
        "share": "not derivable" if share is None else f"{share:.1%}",
    }


def _headcount(run: Run, company: str) -> dict[str, Any]:
    try:
        result = headcount.collect(run, company)
    except FinError as error:
        return {"error": f"{error.code}: {on_screen(error.message)}", "snapshots": []}
    snapshots = []
    for file_id in dict.fromkeys(r["file_id"] for r in result["headcount"]):
        rows = [r for r in result["headcount"] if r["file_id"] == file_id]
        snapshots.append(
            {
                "title": f"{rows[0]['period']} as on {rows[0]['snapshot_date']:%Y-%m-%d}",
                "file_name": rows[0]["file_name"],
                "counts": rows,
                "attrition": [
                    headcount.attrition_line(r)
                    for r in result["attrition"]
                    if r["file_id"] == file_id
                ],
                "top": [_top(r) for r in result["top_earners"] if r["file_id"] == file_id],
            }
        )
    function = result["rule"]
    return {
        "function": f"{function.value} (playbook rule headcount_function, {function.source})",
        "snapshots": snapshots,
        "claims": [claims.format_claim(c) for c in result["claims"]],
    }


def cards(run: Run, company: str) -> dict[str, Any]:
    """{"requests": ..., "headcount": ...} for the open engagement."""
    return {"requests": _requests(run, company), "headcount": _headcount(run, company)}

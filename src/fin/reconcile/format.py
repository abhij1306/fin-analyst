"""The text of a D4 reconciliation result (`fin reconcile`): counts, then the lines to look at.

Detail lines (invoice, ledger, payroll) that are not matched are listed with their item number
(the id `fin query raise --items` takes) and what happens to them: needs a query, in query #n,
listed (below the threshold, fx, not reconciled, unmapped). Month and party lines are roll-ups:
only those that differ are listed. Coverage lines (the cut-off tests, F3) say what was not tested.
A query that holds a line this run no longer has as it was (`store.superseded`) is listed with the
line now in its place, for the user to withdraw it and raise it again.
"""

from collections import Counter
from typing import Any

from fin.diligence.engagement import rupees
from fin.output.listed import slim
from fin.reconcile import bank, gst, tb_queries
from fin.reconcile import tb_vs_statements as tb
from fin.reconcile.base import DETAIL_LEVELS, largest, printed
from fin.reconcile.totals import totals_text

TRIAL_BALANCE = "trial balance"
LEFT = {
    tb.NAME: (TRIAL_BALANCE, "statements"),
    bank.INVOICES: ("bank receipts", "sales invoices (Amount in Rs plus GST)"),
    bank.TB: ("bank statements", TRIAL_BALANCE),
    "bank_vs_ledger": ("bank", "books"),
    "sales_register_vs_statements": ("register", "reported"),
    "purchase_register_vs_statements": ("register", "reported"),
    "service_recast": ("recast", "booked"),
    "sales_register_vs_gl": ("register", "books"),
    "purchase_register_vs_gl": ("register", "books"),
    "gl_vs_tb": ("Ledger Vouchers", TRIAL_BALANCE),
    "payroll_vs_gl": ("payroll", "books"),
    "walkthrough": ("register", "evidence"),
    "sales_cutoff": ("register", "not compared"),
    "purchase_cutoff": ("register", "not compared"),
    "orderbook_vs_register": ("orderbook", "register"),
    **gst.LEFT,
    "rpt_vs_books": ("disclosed", "books"),
    "purchase_register_vs_gstr2b": ("GSTR-2B", "register"),
    "sales_vs_purchases": ("sales", "purchase cost"),
}
CHECK_SIDES = ("left query", "right query")


def _mark(line: dict[str, Any], threshold: Any) -> str:
    if line["query_id"]:
        return f"query #{line['query_id']}"
    if line["needs_query"]:
        return "needs a query: `fin query raise --items`"
    if line["kind"] in ("gst", "tds", "not_reconciled", "unmapped"):
        return "listed, not queried"
    if line["kind"] == "matched":
        return "listed"
    if line["difference"] is None:
        return "no rupee value, listed, not queried"
    return "below the threshold, listed" if abs(line["difference"]) < threshold else "listed"


def _text(line: dict[str, Any], names: tuple[str, str], threshold: Any) -> str:
    item = f"[item #{line['item_id']}] " if line["level"] in DETAIL_LEVELS else ""
    what = f"{line['level']} {line['key']}"
    if line["kind"] in ("unmapped", "not_reconciled"):
        return f"  {item}{line['kind']} {what} ({_mark(line, threshold)}): {line['note']}"
    out = (
        f"  {item}{line['kind']} {what}: {names[0]} {rupees(line['left_amount'])}, {names[1]} "
        f"{rupees(line['right_amount'])}, difference {rupees(line['difference'])} "
        f"({_mark(line, threshold)})"
    )
    for source in (line["left_source"], line["right_source"]):
        if source and line["level"] in DETAIL_LEVELS:
            out += f"\n      {source}"
    if line["note"]:
        out += f"\n      {line['note']}"
    return out


def _money(value: Any, currency: str | None) -> str:
    """Rupees, or a foreign-currency line's amount in its currency, as stored."""
    if currency in (None, "INR"):
        return rupees(value)
    return f"{currency} {'-' if value is None else value}"


def superseded_text(result: dict[str, Any]) -> list[str]:
    """'query #5 (approved) holds item #597 invoice INV-1, which changed: difference ... then,
    now item #637 ...': one line per superseded line of the result."""
    out = []
    for x in result.get("superseded", []):
        then = f"{x['kind']} difference {_money(x['difference'], x['currency'])}"
        if x["now_item_id"] is None:
            now = "this run has no such line"
        else:
            now = (
                f"now [item #{x['now_item_id']}] {x['now_kind']} difference "
                f"{_money(x['now_difference'], x['now_currency'])}"
            )
        out.append(
            f"  query #{x['query_id']} ({x['status']}) holds [item #{x['item_id']}] {x['level']} "
            f"{x['key']} of an earlier run, which changed: then {then}; {now}"
        )
    if out:
        ids = " ".join(sorted({str(x["query_id"]) for x in result["superseded"]}, key=int))
        out.insert(
            0,
            "queries holding a line this run no longer has as it was (not current; nothing was "
            f"withdrawn): withdraw them when the user says so (`fin query withdraw <company> {ids} "
            "--reason ...`) and raise the current lines again",
        )
    return out


def format_result(result: dict[str, Any], shown: int | None = None) -> str:
    """The result as text; with `shown`, at most that many lines of each kind (`base.printed`)."""
    held = superseded_text(result)
    if shown is not None and len(held) > shown + 1:
        held = [*held[: shown + 1], f"  the first {shown} of {len(held) - 1} such lines"]
    return "\n".join([_format(result, shown), *held])


def shown_of(results: list[Any]) -> int:
    """How many lines of each kind a command prints of each result: 20 of one, never under 3."""
    return max(3, 20 // max(len(results), 1))


def every_line(company: str) -> str:
    """Where every line of a result is, those not printed too."""
    sql = "SELECT * FROM recon_items WHERE recon_id = <recon #> ORDER BY abs(difference) DESC"
    return f'every line of a run: `fin sql {company} --limit 0 --sql "{sql}"`'


def brief_result(result: dict[str, Any], shown: int) -> dict[str, Any]:
    """The result for JSON: its counts by kind and the first `shown` lines (`base.largest`)
    without their missing values and the rows behind them (`recon_match_lines`)."""
    lines, held = result["lines"], result.get("superseded") or []
    return {
        **{k: v for k, v in result.items() if k not in ("lines", "superseded")},
        "line_count": len(lines),
        "kinds": Counter(line["kind"] for line in lines),
        "waiting": sum(1 for line in lines if line["needs_query"] and not line["query_id"]),
        "lines": slim(largest([x for x in lines if x["kind"] != "matched"], shown), "match_lines"),
        "superseded_count": len(held),
        "superseded": slim(held[:shown]),
    }


def _format(result: dict[str, Any], shown: int | None) -> str:
    if result["name"] in bank.NAMES:
        return bank.format_result(result, shown)
    if result["name"] == tb.NAME:
        return tb_queries.format_result(result, shown)
    lines, threshold = result["lines"], result["threshold"]
    names = LEFT.get(result["name"], CHECK_SIDES)
    detail = [line for line in lines if line["level"] in DETAIL_LEVELS]
    count = lambda kind: sum(1 for line in detail if line["kind"] == kind)  # noqa: E731
    needing = [line for line in detail if line["needs_query"]]
    not_reconciled = sum(1 for line in lines if line["kind"] == "not_reconciled")
    head = (
        f"{result['name']} {result['period']} (recon #{result['recon_id']}, threshold "
        f"{rupees(threshold)}): {len(detail)} {detail[0]['level'] + ' ' if detail else ''}lines, "
        f"{count('matched')} matched, {len(needing)} at or above the threshold "
        f"({sum(1 for line in needing if line['query_id'])} already in a query), "
        f"{count('fx')} fx, {not_reconciled} not reconciled, "
        f"{count('unmapped')} unmapped"
    )
    out = [head]
    if (total := totals_text(lines, names)) is not None:
        out.append(total)
    differing = [x for x in lines if x["kind"] != "matched" or x["note"]]
    listed = [[line for line in differing if line["level"] in DETAIL_LEVELS]]
    listed += [
        [line for line in differing if line["level"] == level]
        for level in ("account", "month", "party", "coverage")
    ]
    for some in listed:
        out += printed(some, lambda line: _text(line, names, threshold), shown)
    if result["unmapped"]:
        out.append(
            f"{result['unmapped']} ledgers of the Ledger Vouchers are not confirmed to an account "
            "(`fin map ledgers`): the books side may be incomplete"
        )
    return "\n".join(out)

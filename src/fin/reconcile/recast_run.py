"""`fin recast run`: recast the sales register by service period and propose the adjustment.

For each annual period (default: every one of the open engagement) it computes the recast
(`fin.reconcile.recast`) under the engagement's rule `revenue_timing`, read once per run, saves
it as a reconciliation run (`recon_runs`, name service_recast) and proposes a `recast` adjustment
for the period's difference (revenue effect, the matched purchase cost moved with it as the cost
effect, and the EBITDA effect, revenue less cost). The register's first year is still proposed and
says that it is understated; so does a register whose revenue is not the reported revenue, as the
adjustment is applied to reported EBITDA. fin proposes, the user accepts or rejects. Running
again on changed data:

- a proposed recast adjustment of fin's own (`recast_recon_id` set, which only this command
  does) that no longer matches is rejected with the reason "superseded by recast run #n" (fin's
  own proposal replaced, not a decision) and a new one is proposed for what is not yet accepted or
  proposed; one a person proposed by hand is never touched. While gate G2 is not approved nothing
  is replaced (a rejection needs G2, as `fin adjust reject` does): the result says so;
- an accepted one stays; the difference left over is proposed as another adjustment;
- a recast adjustment the user rejected for this very difference stands: nothing is proposed again.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import GateNotApproved, RecastCannotRun
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.diligence import gates
from fin.diligence.adjustments import Evidence, propose_in
from fin.diligence.engagement import company_database, record_event, require_open, rupees
from fin.reconcile import recast, store
from fin.reconcile.base import ZERO
from fin.reconcile.recast import (
    CATEGORY,
    NO_SERVICE_DATES,
    SUPERSEDED,
    Effect,
    adjustment_rows,
    covered,
    less,
    total,
)
from fin.reconcile.timing import Timing, timing_of
from fin.wording import approve_g2_then_run

SHOWN_LINES = 10
REPORTED_GAP = Decimal("0.01")


def effect_of(result: dict[str, Any]) -> Effect:
    """The run's revenue effect and cost effect."""
    found = {
        x["level"]: Decimal(x["difference"])
        for x in result["lines"]
        if x["level"] in ("period", "cost")
    }
    return found["period"], found.get("cost", ZERO)


def _reported_note(con: duckdb.DuckDBPyConnection, period: str, booked: Any) -> str | None:
    """What to know when the register's revenue is more than 1% from the reported revenue."""
    row = con.execute(
        "SELECT value FROM current_facts WHERE account = 'revenue' AND period = ? "
        "AND scope = 'standalone'",
        [period],
    ).fetchone()
    if row is None or booked is None or abs(booked - row[0]) <= abs(row[0]) * REPORTED_GAP:
        return None
    return (
        f"the register's revenue {rupees(booked)} is not the reported revenue {rupees(row[0])}: "
        "the adjustment applies to reported EBITDA, and if the accounts already defer revenue it "
        "defers it twice"
    )


def _g2_approved(run: Run, con: duckdb.DuckDBPyConnection, company: str) -> bool:
    """Whether gate G2 (and G1) is approved now, as `fin adjust reject` requires."""
    try:
        gates.require(gates.context(con, run.root, company), "G2", "fin recast run")
    except GateNotApproved:
        return False
    return True


def _propose(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    result: dict[str, Any],
    timing: Timing,
    notes: list[str],
) -> str:
    """Bring the period's recast adjustments up to date; the sentence that says what happened."""
    period, effect = result["period"], effect_of(result)
    engagement_id = engagement["engagement_id"]
    rows = adjustment_rows(con, engagement_id, period)
    none = effect == (ZERO, ZERO) and not rows
    if total(rows, "accepted", "proposed") == effect:
        if none and (timing.nothing or notes == [NO_SERVICE_DATES]):
            return timing.nothing or "no adjustment needed"
        return (
            "no adjustment needed: no difference"
            if none
            else "adjustments already cover the difference"
        )
    stale = [adj_id for adj_id, status, _, _, ours in rows if status == "proposed" and ours]
    if stale and not _g2_approved(run, con, company):
        return approve_g2_then_run(
            f"proposed adjustment {', '.join(f'#{i}' for i in stale)} no longer matches the "
            "difference; it is not replaced while gate G2 is not approved (a replacement is a "
            "rejection)",
            company,
        )
    for adj_id, status, _, _, ours in rows:
        if status == "proposed" and ours:
            con.execute(
                "UPDATE adjustments SET status = 'rejected', reason = ?, status_run_id = ?, "
                "status_at = ? WHERE adj_id = ?",
                [f"{SUPERSEDED} #{result['recon_id']}", run.run_id, utcnow(), adj_id],
            )
            record_event(run, company, con, "adjustment", adj_id)
    rows = adjustment_rows(con, engagement_id, period)
    if covered(rows, effect):
        return "adjustments already cover the difference"
    revenue, cost = less(effect, total(rows, "accepted", "proposed"))
    [recon_line] = [x for x in result["lines"] if x["level"] == "period"]
    adjustment = propose_in(
        run,
        con,
        company,
        engagement,
        (revenue - cost, revenue, cost),
        period=period,
        scope="standalone",
        category=CATEGORY,
        view="both",
        account="revenue",
        description=(
            f"{timing.label} {period}: revenue recognised under {timing.text} "
            f"{rupees(recon_line['left_amount'])} against {rupees(recon_line['right_amount'])} "
            "booked by invoice date" + "".join(f"; {note}" for note in notes)
        ),
        evidence=Evidence(
            source_ref=f"service_recast {period} (recon #{result['recon_id']})",
            recast_recon_id=result["recon_id"],
        ),
    )
    return (
        f"proposed adjustment #{adjustment['adj_id']} (revenue {rupees(revenue)}, cost "
        f"{rupees(cost)}, EBITDA {rupees(revenue - cost)})"
    )


def _notes(con: duckdb.DuckDBPyConnection, result: dict[str, Any], timing: Timing) -> list[str]:
    """What the adjustment and the output say beside the figures: the first year, the cost not
    matched, and a register that is not the reported revenue."""
    by_level = {x["level"]: x for x in result["lines"] if x["level"] in ("period", "cost")}
    period = by_level["period"]
    notes = [period["note"].removeprefix(timing.nothing or timing.text).removeprefix("; ")]
    if "cost" in by_level:
        notes.append(by_level["cost"]["note"])
        notes.append(_reported_note(con, result["period"], period["right_amount"]) or "")
    return [note for note in notes if note]


def run_recast(run: Run, company: str, period: str | None) -> list[dict[str, Any]]:
    """Recast the period (default: every annual period) in one transaction and propose its
    adjustment. E803 without an open engagement, E863 for a period that is not annual in it or
    without a loaded sales register."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        periods = engagement["periods"].split(",")
        if period is not None and period not in periods:
            raise RecastCannotRun(
                f"{period} is not an annual period of {company}'s open engagement "
                f"({engagement['periods']}); the stub is not recast; nothing recorded"
            )
        results = []
        timing = timing_of(run.root, company, engagement["engagement_id"])
        for chosen in [period] if period else periods:
            result = store.save(
                run,
                con,
                engagement,
                recast.NAME,
                chosen,
                recast.compute(con, company, engagement, chosen, timing),
            )
            result["notes"] = _notes(con, result, timing)
            result["adjustment"] = _propose(
                run, con, company, engagement, result, timing, result["notes"]
            )
            result["timing"] = timing.text
            results.append(result)
    for result in results:
        run.event(
            "recast",
            f"service_recast {result['period']}: {result['adjustment']}",
            context={"company": company, "recon_id": result["recon_id"]},
        )
    return results


def _mark(line: dict[str, Any]) -> str:
    if line["query_id"]:
        return f"query #{line['query_id']}"
    return (
        "needs a query: `fin query raise --items`"
        if line["needs_query"]
        else "below the threshold, listed"
    )


def _shortest(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(lines, key=lambda x: -abs(x["difference"]))[:SHOWN_LINES]


def _more(lines: list[dict[str, Any]], what: str) -> list[str]:
    left = len(lines) - SHOWN_LINES
    return [f"  and {left} more {what} (--json lists every line)"] if left > 0 else []


def format_result(result: dict[str, Any], money: Callable[[Any], str]) -> str:
    """The period, its notes, the months and the largest invoices; an undated invoice, which goes
    into a query, in exact rupees."""
    lines = result["lines"]
    [head] = [x for x in lines if x["level"] == "period"]
    if result["notes"] == [NO_SERVICE_DATES]:
        return f"service_recast {result['period']} (recon #{result['recon_id']}): {head['note']}"
    undated = [x for x in lines if x["kind"] == "undated"]
    out = [
        f"service_recast {result['period']} (recon #{result['recon_id']}, threshold "
        f"{money(result['threshold'])}, {result['timing']}): recast {money(head['left_amount'])}, "
        f"booked {money(head['right_amount'])}, difference {money(head['difference'])} (revenue "
        f"effect); {len(undated)} sales invoices without service dates; {result['adjustment']}"
    ]
    out += [f"  note: {note}" for note in result["notes"]]
    changed = {
        level: [x for x in lines if x["level"] == level and x["kind"] != "matched"]
        for level in ("cost", "month", "schedule")
    }
    for line in changed["cost"] + changed["month"] + _shortest(changed["schedule"]):
        note = f" ({line['note']})" if line["note"] and line["level"] != "cost" else ""
        out.append(
            f"  {line['level']} {line['key']}: recast {money(line['left_amount'])}, booked "
            f"{money(line['right_amount'])}, difference {money(line['difference'])}{note}"
        )
    out += _more(changed["schedule"], "invoices recast")
    for line in _shortest(undated):
        out.append(
            f"  [item #{line['item_id']}] undated invoice {line['key']}: "
            f"{rupees(line['left_amount'])} ({_mark(line)})\n      {line['left_source']}\n      "
            f"{line['note']}"
        )
    return "\n".join(out + _more(undated, "undated invoices"))

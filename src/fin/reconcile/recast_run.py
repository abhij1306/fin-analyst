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
  does) that no longer matches (its amounts, or whether its
  cost is known) is rejected with the reason "superseded by recast run #n" (fin's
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
from fin.reconcile.base import ZERO, largest
from fin.reconcile.recast import (
    CATEGORY,
    COST_NOT_KNOWN,
    NO_SERVICE_DATES,
    SUPERSEDED,
    AdjustmentRow,
    Effect,
    adjustment_rows,
    covered,
    less,
    total,
)
from fin.reconcile.timing import Timing, timing_of
from fin.wording import approve_g2_then_run

REPORTED_GAP = Decimal("0.01")
SAID = ("period", "cost", COST_NOT_KNOWN)
UNDATED = 5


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


def _nothing_to_propose(rows: list[Any], effect: Effect, timing: Timing, notes: list[str]) -> str:
    """What the result says when the adjustments there are add up to the difference."""
    if rows or effect != (ZERO, ZERO):
        return "adjustments already cover the difference"
    if timing.nothing or notes == [NO_SERVICE_DATES]:
        return timing.nothing or "no adjustment needed"
    return "no adjustment needed: no difference"


def _cost_changed(
    con: duckdb.DuckDBPyConnection, result: dict[str, Any], rows: list[AdjustmentRow]
) -> bool:
    """Whether a proposal of fin's own says that its cost is not known and this run knows it, or the
    other way round: the figures may be the same, what the user may accept is not."""
    ours = [adj_id for adj_id, status, _, _, made in rows if status == "proposed" and made]
    unknown = any(x["level"] == COST_NOT_KNOWN for x in result["lines"])
    found = con.execute(
        "SELECT count(*) FROM adjustments a WHERE list_contains(?::INTEGER[], adj_id) AND EXISTS "
        "(SELECT 1 FROM recon_items i WHERE i.recon_id = a.recast_recon_id AND i.level = ?) <> ?",
        [ours, COST_NOT_KNOWN, unknown],
    ).fetchone()
    return found is not None and found[0] > 0


def _supersede(
    run: Run, con: duckdb.DuckDBPyConnection, company: str, stale: list[int], recon_id: int
) -> None:
    """Reject fin's own proposals that no longer match the difference."""
    for adj_id in stale:
        con.execute(
            "UPDATE adjustments SET status = 'rejected', reason = ?, status_run_id = ?, "
            "status_at = ? WHERE adj_id = ?",
            [f"{SUPERSEDED} #{recon_id}", run.run_id, utcnow(), adj_id],
        )
        record_event(run, company, con, "adjustment", adj_id)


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
    if total(rows, "accepted", "proposed") == effect and not _cost_changed(con, result, rows):
        return _nothing_to_propose(rows, effect, timing, notes)
    stale = [adj_id for adj_id, status, _, _, ours in rows if status == "proposed" and ours]
    if stale and not _g2_approved(run, con, company):
        return approve_g2_then_run(
            f"proposed adjustment {', '.join(f'#{i}' for i in stale)} no longer matches the "
            "difference; it is not replaced while gate G2 is not approved (a replacement is a "
            "rejection)",
            company,
        )
    _supersede(run, con, company, stale, result["recon_id"])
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
    if any(x["level"] == COST_NOT_KNOWN for x in result["lines"]):
        return (
            f"proposed adjustment #{adjustment['adj_id']} (revenue {rupees(revenue)}), not ready "
            "to accept: its EBITDA effect is not known"
        )
    return (
        f"proposed adjustment #{adjustment['adj_id']} (revenue {rupees(revenue)}, cost "
        f"{rupees(cost)}, EBITDA {rupees(revenue - cost)})"
    )


def _notes(con: duckdb.DuckDBPyConnection, result: dict[str, Any], timing: Timing) -> list[str]:
    """What the adjustment and the output say beside the figures: the first year, the cost not
    matched, and a register that is not the reported revenue."""
    by_level = {x["level"]: x for x in result["lines"] if x["level"] in SAID}
    period = by_level["period"]
    notes = [period["note"].removeprefix(timing.nothing or timing.text).removeprefix("; ")]
    if "cost" in by_level:
        notes.append(by_level["cost"]["note"])
        notes.append(by_level.get(COST_NOT_KNOWN, {}).get("note") or "")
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


def format_result(result: dict[str, Any], money: Callable[[Any], str], *, full: bool) -> str:
    """The period, its notes, the cost and the largest undated invoices that need a query (exact
    rupees); with `full` also each month and every line that moved."""
    lines = result["lines"]
    [head] = [x for x in lines if x["level"] == "period"]
    if result["notes"] == [NO_SERVICE_DATES]:
        return f"service_recast {result['period']} (recon #{result['recon_id']}): {head['note']}"

    def spread(line: dict[str, Any]) -> str:
        note = f" ({line['note']})" if line["note"] and line["level"] not in SAID else ""
        named = "" if line["level"] in SAID else f"  {line['level']} {line['key']}: "
        return (
            f"{named}recast {money(line['left_amount'])}, booked "
            f"{money(line['right_amount'])}, difference {money(line['difference'])}{note}"
        )

    out = [
        f"service_recast {result['period']} (recon #{result['recon_id']}, threshold "
        f"{money(result['threshold'])}, {result['timing']}): revenue {spread(head)}; "
        f"{result['adjustment']}"
    ]
    out += [f"  cost: {spread(x)}" for x in lines if x["level"] == "cost"]
    out += [f"  note: {note}" for note in result["notes"]]
    out += [f"  note: {x['note']}" for x in lines if x["level"] == "coverage"]
    undated = [x for x in lines if x["kind"] == "undated"]
    waiting = [x for x in undated if x["needs_query"] and not x["query_id"]]
    out.append(
        f"  sales invoices without service dates: {len(undated)}, {len(waiting)} need a query"
        + "".join(f"; {_undated_text(x)}" for x in largest(waiting, UNDATED))
    )
    if full:
        moved = [x for x in lines if x["kind"] != "matched"]
        out += [spread(x) for x in moved if x["level"] in ("month", "schedule")]
        out += [f"  {_undated_text(x)}, {x['left_source']}: {x['note']}" for x in undated]
    return "\n".join(out)


def _undated_text(line: dict[str, Any]) -> str:
    held = f" (query #{line['query_id']})" if line["query_id"] else ""
    return f"[item #{line['item_id']}] {line['key']} {rupees(line['left_amount'])}{held}"

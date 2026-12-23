"""Gate G3 Recast's checks (docs/product.md, "Diligence rules and concepts"), for
`fin.diligence.gates`.

Once a sales register is loaded, for every annual period of the engagement the checklist says:

- the recast ran on the current data (its latest run's input hash equals what it compares now);
- every sales invoice at or above the threshold that has no service dates is in a query, but for
  goods and under the rule `invoice_date` (`recast`'s one coverage line says how many);
- the period's recast difference has a proposed or decided recast adjustment
  (`fin.reconcile.recast_run.covered`).

Contracts are optional evidence and not checked. Without a loaded sales register there is nothing
to recast: one passing line says so. The inputs (each period's run and current hash, the undated
lines and their queries, the recast adjustments) go into G3's hash, so new data, a new query or a
decided adjustment reopens it.
"""

from decimal import Decimal
from typing import Any

from fin import wording
from fin.diligence.engagement import rupees
from fin.reconcile import recast, store
from fin.reconcile.base import ZERO
from fin.reconcile.recast import Effect, adjustment_rows, covered

Line = tuple[bool, str]


def _periods(ctx: Any) -> list[str]:
    if not recast.has_lines(ctx.con, ctx.engagement["engagement_id"]):
        return []
    return ctx.engagement["periods"].split(",")


def _effect(ctx: Any, recon_id: int) -> tuple[Effect, str]:
    """The run's revenue and cost effect, and what it recognised without needing service dates."""
    rows = ctx.con.execute(
        "SELECT level, difference, note FROM recon_items WHERE recon_id = ? AND level IN "
        "('period', 'cost', 'coverage')",
        [recon_id],
    ).fetchall()
    found = {level: Decimal(difference) for level, difference, _ in rows if difference is not None}
    aside = [n for level, _, n in rows if level == "coverage" or n == recast.NO_SERVICE_DATES]
    return (found["period"], found.get("cost", ZERO)), "; ".join(aside)


def _period_lines(ctx: Any, period: str) -> list[Line]:
    engagement = ctx.engagement
    latest = store.latest_run(ctx.con, engagement["engagement_id"], recast.NAME, period)
    now = recast.current_hash(ctx.con, ctx.root, ctx.company, engagement, period)
    command = f"fin recast run {ctx.company} --period {period}"
    if latest is None:
        return [(False, wording.run_again(f"{period}: the recast has not run", command))]
    if latest[1] != now:
        said = f"{period}: the recast ran on data that has changed since"
        return [(False, wording.run_again(said, command))]
    problems: list[Line] = []
    if open_lines := store.open_lines(ctx.con, latest[0]):
        said = (
            f"{period}: {open_lines} sales invoices at or above the threshold have no service "
            "dates and are not in a query (goods need none once the user confirms their product's "
            "class, `fin map products`)"
        )
        problems.append(
            (False, wording.lines_not_in_a_query(said, ctx.company, recast.NAME, period))
        )
    effect, aside = _effect(ctx, latest[0])
    difference = effect[0]
    if not covered(adjustment_rows(ctx.con, engagement["engagement_id"], period), effect):
        said = (
            f"{period}: the recast difference {rupees(difference)} has no proposed or decided "
            "recast adjustment"
        )
        problems.append((False, wording.run_again(said, command)))
    said = (
        f"{period}: the recast ran; every other invoice at or above the threshold without service "
        f"dates is in a query; the difference {rupees(difference)} has a recast adjustment"
    )
    return problems or [(True, f"{said} ({aside})" if aside else said.replace("other ", ""))]


def checklist(ctx: Any) -> list[Line]:
    """G3's lines (`ctx`: a `fin.diligence.gates.Context`)."""
    periods = _periods(ctx)
    if not periods:
        return [(True, "no sales register loaded: nothing to recast")]
    return [line for period in periods for line in _period_lines(ctx, period)]


def inputs(ctx: Any) -> dict[str, Any]:
    """G3's input: per period the latest run, the hash now, the lines that need a query with their
    queries, and the recast adjustments."""
    engagement = ctx.engagement
    runs = []
    for period in _periods(ctx):
        latest = store.latest_run(ctx.con, engagement["engagement_id"], recast.NAME, period)
        runs.append(
            [
                period,
                None if latest is None else latest[1],
                recast.current_hash(ctx.con, ctx.root, ctx.company, engagement, period),
                store.query_rows(ctx.con, None if latest is None else latest[0]),
                adjustment_rows(ctx.con, engagement["engagement_id"], period),
            ]
        )
    return {"recast": runs} if runs else {}

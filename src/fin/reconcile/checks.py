"""Gate G2 Reconciliation's reconciliation checks (docs/product.md, "Diligence rules and concepts"),
for `fin.diligence.gates`.

A reconciliation is required for a period when its inputs are loaded (sales and purchase register
vs GL: the period's Ledger Vouchers and registers covering it; gl_vs_tb: its trial balance and
Ledger Vouchers; payroll_vs_gl: an annual period's payroll file and Ledger Vouchers). The
reconciliations in `NOT_GATED` (tb_vs_statements, which is gate G1's, bank_vs_invoices, a list to
read, purchase_register_vs_gstr2b and sales_vs_purchases) are never required. The stub is checked
like an annual period, except payroll and the reported figures. For each required one the checklist
says:

- it ran on the current data (its latest run's input hash equals what is compared now);
- every line at or above the threshold (needs_query) is in a query, the line that adds up the
  smaller ones too (`store.TOTAL`); not reconciled and unmapped lines are listed, not queried;
- a cut-off test whose register has no date to test with says that it tested nothing. It holds the
  gate no more than before: the user sees it and may ask for the dates.

A period whose bank lines have no bank ledger in the books to be compared with says so, and so does
an engagement with nothing required. The inputs (what each required run compared, its lines that
need a query and their queries, never a run's ids) go into G2's hash: a new query on a line or a run
on changed data reopens it, running again on the same data does not.
"""

from typing import Any

import duckdb

from fin import wording
from fin.reconcile import (
    NOT_GATED,
    RECONCILIATIONS,
    applies,
    bank_ledger,
    now,
    periods_of,
    store,
)

Line = tuple[bool, str]
NOTHING = (
    "nothing was reconciled: no register, bank statement or Ledger Vouchers with another source to "
    "compare them with are loaded"
)


def required(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (name, period)
        for period in periods_of(engagement)
        for name in RECONCILIATIONS
        if name not in NOT_GATED and applies(con, engagement, name, period)
    ]


def _current(ctx: Any, name: str, period: str) -> str:
    """The hash of what the reconciliation compares now, or the E840 message when it cannot run."""
    current, error = now(ctx.con, ctx.company, ctx.engagement, name, period)
    return f"cannot run: {error}" if error is not None else f"hash:{current}"


def _line(ctx: Any, name: str, period: str) -> Line:
    latest = store.latest_run(ctx.con, ctx.engagement["engagement_id"], name, period)
    state = _current(ctx, name, period)
    command = f"fin reconcile {ctx.company} {name} --period {period}"
    if not state.startswith("hash:"):
        return False, f"{period}: {name} {state}"
    if latest is None:
        return False, wording.reconcile_again(f"{period}: {name} has not run", command)
    if latest[1] != state[5:]:
        said = f"{period}: {name} ran on data that has changed since"
        return False, wording.reconcile_again(said, command)
    fx, unreconciled = store.kind_counts(ctx.con, latest[0])
    if open_lines := store.open_lines(ctx.con, latest[0]):
        said = f"{period}: {name}: {open_lines} lines at or above the threshold are not in a query"
        return False, wording.lines_not_in_a_query(said, ctx.company, name, period)
    if (why := store.untested(ctx.con, latest[0])) is not None:
        return True, f"{period}: {name} ran but {why}"
    listed = [
        f"{n} {what} listed, not queried"
        for n, what in ((fx, "fx"), (unreconciled, "not reconciled"))
        if n
    ]
    held = [row[3] for row in store.query_rows(ctx.con, latest[0])]
    if held:
        queries = len(set(held))
        listed.insert(0, f"{len(held)} lines in {queries} {'query' if queries == 1 else 'queries'}")
    extra = f" ({'; '.join(listed)})" if listed else ""
    return True, f"{period}: {name} ran; every line at or above the threshold is in a query{extra}"


def checklist(ctx: Any) -> list[Line]:
    """The reconciliation lines of G2's checklist (`ctx`: a `fin.diligence.gates.Context`)."""
    needed = required(ctx.con, ctx.engagement)
    lines = [_line(ctx, name, period) for name, period in needed]
    for period in periods_of(ctx.engagement):
        if (why := bank_ledger.not_compared(ctx.con, ctx.engagement, period)) is not None:
            said = f"{period}: the bank lines were not compared with the books: {why}"
            lines.append((True, said))
    return lines if needed else [*lines, (True, NOTHING)]


def inputs(ctx: Any) -> dict[str, Any]:
    """G2's reconciliation input: per required run, the current hash and its lines that need a
    query or are in one."""
    runs = []
    for name, period in required(ctx.con, ctx.engagement):
        latest = store.latest_run(ctx.con, ctx.engagement["engagement_id"], name, period)
        items = store.query_rows(ctx.con, None if latest is None else latest[0])
        compared = None if latest is None else latest[1]
        runs.append([name, period, compared, _current(ctx, name, period), items])
    return {"reconciliations": runs} if runs else {}

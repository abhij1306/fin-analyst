"""Saving a run of `tb_vs_statements` (`fin.reconcile.tb_vs_statements`): the one reconciliation
that drafts its own accountant queries, so `fin.reconcile.run_new` saves its runs here and every
other's with `fin.reconcile.store.save`.

A line whose difference (trial balance - statements) is at or above the engagement threshold gets
a DRAFT accountant query (origin 'recon'): fin never approves or sends one. A line that had one in
an earlier run of the same period, with the same account and amounts (and the query not
withdrawn), keeps it. A draft of an earlier run whose line this run no longer has (a ledger mapping
was fixed) is listed as stale for the user to withdraw; fin withdraws nothing. A line below the
threshold is listed only. While any ledger is unmapped no query is drafted: the difference may be
fin's own mapping gap. Differences are queried, never fixed: nothing here changes company data.

The run is a `recon_runs` row with the hash of what it compared (`fin.reconcile.base.input_hash`,
which gate G1 compares with what is compared now) and its `recon_items`, written by
`fin.reconcile.store`.
"""

from typing import Any

import duckdb

from fin.audit.errors import ReconNotPossible
from fin.audit.logger import Run
from fin.diligence.engagement import rupees
from fin.diligence.queries import draft_in
from fin.playbook import values
from fin.reconcile import store
from fin.reconcile.base import Computed, input_hash, printed
from fin.reconcile.tb_vs_statements import NAME, SCOPE, trial_balance
from fin.reconcile.totals import totals_text


def _question(period: str, line: dict[str, Any]) -> str:
    left = (
        f"the trial balance ledgers mapped to {line['account']} total {rupees(line['left_amount'])}"
    )
    if line["kind"] == "right_only":
        left = f"no trial balance ledger maps to {line['account']}"
    right = f"the audited standalone statement shows {rupees(line['right_amount'])}"
    if line["kind"] == "left_only":
        right = "the audited standalone statements show no figure for it"
    return (
        f"{period}: {left}; {right} (difference {rupees(line['difference'])}). "
        "Please explain the difference."
    )


def _earlier_query(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str, line: dict[str, Any]
) -> int | None:
    row = con.execute(
        "SELECT i.query_id FROM recon_items i JOIN recon_runs r USING (recon_id) "
        "JOIN accountant_queries q ON q.query_id = i.query_id AND q.status <> 'withdrawn' "
        "WHERE r.engagement_id = ? AND r.name = ? AND r.period = ? AND i.account = ? "
        "AND i.left_amount IS NOT DISTINCT FROM ? AND i.right_amount IS NOT DISTINCT FROM ? "
        "AND i.query_id IS NOT NULL ORDER BY r.recon_id DESC LIMIT 1",
        [engagement_id, NAME, period, line["account"], line["left_amount"], line["right_amount"]],
    ).fetchone()
    return row[0] if row else None


def save(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    period: str,
    computed: Computed,
) -> dict[str, Any]:
    """Draft the queries of the run's lines, then record the run and its lines (in the caller's
    transaction). Returns the result `format_result` shows."""
    engagement_id, threshold = engagement["engagement_id"], values.query_threshold(con)
    compared = input_hash(computed, threshold)
    tb = trial_balance(con, engagement_id, period)
    if tb is None:
        raise ReconNotPossible(f"{company} {period}: no loaded trial balance; nothing recorded")
    lines = [dict(line) for line in computed.lines]
    unmapped = [line["ledger"] for line in lines if line["kind"] == "unmapped"]
    drafted, kept = [], []
    for line in lines:
        line["needs_query"] = (
            not unmapped
            and line["kind"] not in ("matched", "unmapped")
            and abs(line["difference"]) >= threshold
        )
        line["query_id"] = None
        if not line["needs_query"]:
            continue
        line["query_id"] = _earlier_query(con, engagement_id, period, line)
        if line["query_id"] is not None:
            kept.append(line["query_id"])
            continue
        query = draft_in(
            run,
            company,
            con,
            engagement,
            {
                "origin": "recon",
                "finding_id": None,
                "period": period,
                "scope": SCOPE,
                "question": _question(period, line),
                "amount": line["difference"],
                "sources": "; ".join(s for s in (line["left_source"], line["right_source"]) if s),
            },
        )
        line["query_id"] = query["query_id"]
        drafted.append(query["query_id"])
    stale = [] if unmapped else _stale_drafts(con, engagement_id, period, drafted + kept)
    recon_id = store.insert_run(run, con, engagement, NAME, period, computed, compared)
    store.insert_lines(con, recon_id, lines)
    return {
        "recon_id": recon_id,
        "name": NAME,
        "period": period,
        "file_name": tb[1],
        "threshold": threshold,
        "lines": lines,
        "unmapped": unmapped,
        "drafted": drafted,
        "kept": kept,
        "stale": stale,
    }


def _stale_drafts(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str, current: list[int]
) -> list[int]:
    """Drafts fin made from an earlier run of the period whose line this run no longer has (a
    mapping was fixed, a figure corrected). fin never withdraws a query itself: they are listed for
    the user to withdraw."""
    rows = con.execute(
        "SELECT DISTINCT q.query_id FROM accountant_queries q "
        "JOIN recon_items i ON i.query_id = q.query_id JOIN recon_runs r USING (recon_id) "
        "WHERE q.engagement_id = ? AND q.origin = 'recon' AND q.status = 'draft' "
        "AND r.name = ? AND r.period = ? ORDER BY q.query_id",
        [engagement_id, NAME, period],
    ).fetchall()
    return [query_id for (query_id,) in rows if query_id not in current]


def _line_text(line: dict[str, Any], threshold: Any) -> str:
    if line["query_id"]:
        mark = f"query #{line['query_id']}"
    elif abs(line["difference"]) < threshold:
        mark = "below the threshold"
    else:
        mark = "no query yet"
    return (
        f"  [item #{line['item_id']}] {line['kind']} {line['account']}: trial balance "
        f"{rupees(line['left_amount'])}, "
        f"statements {rupees(line['right_amount'])}, difference {rupees(line['difference'])}"
        f" ({mark})"
    )


def format_result(result: dict[str, Any], shown: int | None = None) -> str:
    lines, threshold = result["lines"], result["threshold"]
    accounts = [line for line in lines if line["kind"] != "unmapped"]
    matched = sum(1 for line in accounts if line["kind"] == "matched")
    above = [
        line
        for line in accounts
        if line["kind"] != "matched" and abs(line["difference"]) >= threshold
    ]
    below = len(accounts) - matched - len(above)
    head = (
        f"{result['name']} {result['period']} (recon #{result['recon_id']}, {result['file_name']}"
        f", threshold {rupees(threshold)}): {len(accounts)} accounts, {matched} matched, "
        f"{len(above)} at or above the threshold, {below} below it (listed)"
    )
    out = [head]
    if (total := totals_text(accounts, ("trial balance", "statements"), every=True)) is not None:
        out.append(total)
    if result["drafted"] or result["kept"]:
        out.append(
            f"draft queries: {', '.join(f'#{i}' for i in result['drafted']) or 'none new'}"
            + (
                f"; already raised: {', '.join(f'#{i}' for i in result['kept'])}"
                if result["kept"]
                else ""
            )
        )
    differing = [line for line in accounts if line["kind"] != "matched"]
    out += printed(differing, lambda line: _line_text(line, threshold), shown)
    if result.get("stale"):
        ids = " ".join(str(i) for i in result["stale"])
        out.append(
            f"stale draft queries: {', '.join(f'#{i}' for i in result['stale'])}: their difference "
            "is not in this run (a mapping or figure changed); nothing was withdrawn: withdraw "
            f"them when the user says so (`fin query withdraw <company> {ids} --reason ...`)"
        )
    if result["unmapped"]:
        named = result["unmapped"][:shown]
        more = len(result["unmapped"]) - len(named)
        out.append(
            f"{len(result['unmapped'])} ledgers not mapped to an account (flagged, not guessed; "
            "no query is drafted until every ledger is confirmed, `fin map ledgers`): "
            + ", ".join(named)
            + (f" and {more} more" if more else "")
        )
    return "\n".join(out)

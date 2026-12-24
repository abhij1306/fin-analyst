"""Saving a run of `tb_vs_statements` (`fin.reconcile.tb_vs_statements`): the one reconciliation
that drafts its own accountant queries, so `fin.reconcile.run_new` saves its runs here and every
other's with `fin.reconcile.store.save`.

A line whose difference (trial balance - statements) is at or above the engagement threshold gets
a DRAFT accountant query (origin 'recon'): fin never approves or sends one. A line that had one in
an earlier run of the same period, with the same account and amounts (and the query not
withdrawn), keeps it. Two lines that cancel (the current part of a term loan, short-term in the
statements and long-term in the trial balance) are one point and get one query (`_other_halves`).
A draft of an earlier run whose line this run no longer has (a ledger mapping was fixed) is stale:
the user withdraws all of them in one step (`store.stale_queries`); fin withdraws nothing. A line
below the threshold is listed only. While any ledger is unmapped no query is drafted: the
difference may be fin's own mapping gap. Differences are queried, never fixed: nothing here changes
company data.

The run is a `recon_runs` row with the hash of what it compared (`fin.reconcile.base.input_hash`,
which gate G1 compares with what is compared now) and its `recon_items`, written by
`fin.reconcile.store`.
"""

from collections import defaultdict
from typing import Any

import duckdb

from fin.audit.errors import ReconNotPossible
from fin.audit.logger import Run
from fin.diligence.engagement import rupees
from fin.diligence.ledgers import side
from fin.diligence.queries import draft_in
from fin.playbook import values
from fin.reconcile import store
from fin.reconcile.base import ZERO, Computed, input_hash, printed
from fin.reconcile.tb_vs_statements import NAME, SCOPE, dictionary_of, trial_balance
from fin.reconcile.totals import totals_text

INSTALMENTS = """
SELECT e.ledger, e.debit, count(DISTINCT date_trunc('month', e.entry_date)) AS months
FROM ledger_entries e JOIN source_files s USING (file_id)
JOIN ledger_accounts a ON a.ledger = e.ledger AND a.status = 'confirmed'
WHERE s.engagement_id = ? AND s.status = 'loaded' AND s.period = ? AND e.debit > 0
    AND a.account = 'lt_borrowings'
GROUP BY e.ledger, e.debit HAVING months >= 6
QUALIFY row_number() OVER (PARTITION BY e.ledger ORDER BY months DESC, e.debit DESC) = 1
"""


def _instalments(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str, pair: list[dict[str, Any]]
) -> str:
    """What 12 months of the year's regular loan instalments come to, beside the current part of a
    loan: said when long- and short-term borrowings are the two halves of one amount."""
    if {x["account"] for x in pair} != {"lt_borrowings", "st_borrowings"}:
        return ""
    paid = con.execute(INSTALMENTS, [engagement_id, period]).fetchall()
    year = sum((12 * debit for _, debit, _ in paid), ZERO)
    current = abs(pair[0]["difference"])
    if not paid or year == current:
        return ""
    ledgers = ", ".join(f"{ledger} {rupees(debit)} a month" for ledger, debit, _ in paid)
    return (
        f" The year's regular instalments ({ledgers}) come to {rupees(year)} over 12 months, "
        f"beside the {rupees(current)} shown as the current part."
    )


def _question(
    period: str, line: dict[str, Any], half: dict[str, Any] | None, instalments: str
) -> str:
    left = (
        f"the trial balance ledgers mapped to {line['account']} total {rupees(line['left_amount'])}"
    )
    if line["kind"] == "right_only":
        left = f"no trial balance ledger maps to {line['account']}"
    right = f"the audited standalone statement shows {rupees(line['right_amount'])}"
    if line["kind"] == "left_only":
        right = "the audited standalone statements show no figure for it"
    also = (
        f" {half['account']} differs by {rupees(half['difference'])}, the other half of the same "
        "amount: it looks like one amount grouped differently in the two."
        if half
        else ""
    )
    return (
        f"{period}: {left}; {right} (difference {rupees(line['difference'])}).{also}"
        f"{instalments} Please explain the difference."
    )


def _other_halves(
    con: duckdb.DuckDBPyConnection, company: str, lines: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """account -> the line that cancels its difference: the only two lines of that amount, one
    debit and one credit."""
    amounts: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for line in lines:
        amounts[abs(line["difference"])].append(line)
    accounts, out = dictionary_of(con, company), {}
    for pair in amounts.values():
        if len(pair) == 2 and not sum(x["difference"] * side(accounts, x["account"]) for x in pair):
            out |= {pair[0]["account"]: pair[1], pair[1]["account"]: pair[0]}
    return out


def _earlier_query(
    con: duckdb.DuckDBPyConnection,
    engagement_id: int,
    period: str,
    line: dict[str, Any],
    now: dict[str, tuple[Any, Any]],
) -> int | None:
    """The query an earlier run raised on the line as it is. One not sent yet that also asks about
    another account is reused only while that account's figures (`now`) are the same too: its words
    give them."""
    row = con.execute(
        "SELECT i.query_id, i.recon_id, q.status FROM recon_items i "
        "JOIN recon_runs r USING (recon_id) "
        "JOIN accountant_queries q ON q.query_id = i.query_id AND q.status <> 'withdrawn' "
        "WHERE r.engagement_id = ? AND r.name = ? AND r.period = ? AND i.account = ? "
        "AND i.left_amount IS NOT DISTINCT FROM ? AND i.right_amount IS NOT DISTINCT FROM ? "
        "AND i.query_id IS NOT NULL ORDER BY r.recon_id DESC LIMIT 1",
        [engagement_id, NAME, period, line["account"], line["left_amount"], line["right_amount"]],
    ).fetchone()
    if row is None or row[2] not in ("draft", "approved"):
        return row[0] if row else None
    asked = con.execute(
        "SELECT account, left_amount, right_amount FROM recon_items WHERE query_id = ? "
        "AND recon_id = ?",
        row[:2],
    ).fetchall()
    return row[0] if all(now.get(a) == (left, right) for a, left, right in asked) else None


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
    halves = _other_halves(
        con, company, [x for x in lines if x["kind"] not in ("matched", "unmapped")]
    )
    figures = [x for x in lines if x["kind"] != "unmapped"]
    now = {x["account"]: (x["left_amount"], x["right_amount"]) for x in figures}
    for line in lines:
        line["needs_query"] = (
            not unmapped
            and line["kind"] not in ("matched", "unmapped")
            and abs(line["difference"]) >= threshold
        )
        line["query_id"] = None
        if not line["needs_query"]:
            continue
        half = halves.get(line["account"])
        earlier = _earlier_query(con, engagement_id, period, line, now)
        line["query_id"] = earlier or (half or {}).get("query_id")
        if line["query_id"] is not None:
            if line["query_id"] not in (*drafted, *kept):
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
                "question": _question(
                    period,
                    line,
                    half,
                    _instalments(con, engagement_id, period, [line, half]) if half else "",
                ),
                "amount": line["difference"],
                "sources": "; ".join(s for s in (line["left_source"], line["right_source"]) if s),
            },
        )
        line["query_id"] = query["query_id"]
        drafted.append(query["query_id"])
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
        "stale": store.stale_queries(con, engagement_id, NAME, period),
    }


def stale_text(ids: list[int]) -> str:
    """The queries that hold a line of an earlier run only, and the one step that drops them."""
    return (
        f"stale queries (their line changed or is gone since; nothing was withdrawn): "
        f"{', '.join(f'#{i}' for i in ids)}: when the user says so, `fin query withdraw <company> "
        "--stale --reason ...` withdraws them all"
    )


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
        out.append(stale_text(result["stale"]))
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

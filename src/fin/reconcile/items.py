"""`fin query raise --items 12,13,14`, or `--recon <name> --period <P> [--party <party>]` for all of
its lines still to decide: one accountant query (an issue) for many recon lines.

Claude groups the lines at or above the threshold of one period into an issue and drafts its
wording; the user approves it like any query. The query's amount is the lines' differences added
up without their signs; its sources are the lines' two sources; `query_items` links the lines, so
the count and value of each kind of difference come from it. The lines must be in the latest run of
their reconciliation, on data that has not changed since (E841), and be lines that need a query and
are in no active query (a withdrawn one leaves its lines open) (E842).
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import ReconItemNotQueryable, ReconItemUnknown
from fin.audit.logger import Run
from fin.db.conn import transaction
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, require_open, rupees
from fin.diligence.queries import draft_in
from fin.reconcile import current_hash, store

SHOWN = 10


def parse_ids(text: str) -> list[int]:
    """'12,13, 14' -> [12, 13, 14]. ValueError for anything else."""
    ids = [int(part.strip()) for part in text.split(",") if part.strip()]
    if not ids:
        raise ValueError("no item ids")
    return list(dict.fromkeys(ids))


def waiting(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    period: str,
    party: str | None,
) -> list[int]:
    """The lines of the reconciliation's latest run that need a query and are in none, all of them
    or the party's. E842 when there are none."""
    latest = store.latest_run(con, engagement["engagement_id"], name, period)
    rows = con.execute(
        "SELECT i.item_id FROM recon_items i LEFT JOIN accountant_queries q USING (query_id) "
        "WHERE i.recon_id = ? AND i.needs_query AND (q.query_id IS NULL OR q.status = 'withdrawn') "
        "AND (?::VARCHAR IS NULL OR i.party = ?) ORDER BY i.item_id",
        [latest[0] if latest else None, party, party],
    ).fetchall()
    if not rows:
        of = f" of {party}" if party is not None else ""
        raise ReconItemNotQueryable(
            f"{name} {period} has no line{of} waiting for a query; nothing raised"
        )
    return [item_id for (item_id,) in rows]


def _lines(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    engagement: dict[str, Any],
    ids: list[int],
) -> list[dict[str, Any]]:
    found = {
        row["item_id"]: row
        for row in fetch_dicts(
            con,
            "SELECT i.*, r.engagement_id, r.name, r.period, r.input_hash, "
            "(SELECT status FROM accountant_queries q WHERE q.query_id = i.query_id) AS "
            "query_status, r.recon_id = (SELECT max(recon_id) "
            "FROM recon_runs WHERE engagement_id = r.engagement_id AND name = r.name "
            "AND period = r.period) AS is_latest FROM recon_items i JOIN recon_runs r "
            "USING (recon_id) WHERE list_contains(?::INTEGER[], i.item_id)",
            [ids],
        )
    }
    unknown = [
        i for i in ids if i not in found or found[i]["engagement_id"] != engagement["engagement_id"]
    ]
    if unknown:
        raise ReconItemUnknown(
            f"reconciliation lines {', '.join(f'#{i}' for i in unknown)} are not lines of the "
            f"open engagement; nothing raised. Take the ids from the latest `fin reconcile`"
        )
    stale = [i for i in ids if not found[i]["is_latest"]]
    if stale:
        raise ReconItemUnknown(
            f"reconciliation lines {', '.join(f'#{i}' for i in stale)} are not in the latest run "
            "of their reconciliation (it was run again since); nothing raised. Take the ids from "
            "the latest `fin reconcile`"
        )
    runs = {(line["name"], line["period"], line["input_hash"]) for line in found.values()}
    changed = sorted(
        (name, period)
        for name, period, compared in runs
        if current_hash(con, root, company, engagement, name, period) != compared
    )
    if changed:
        raise ReconItemUnknown(
            "the data of "
            + ", ".join(f"{name} {period}" for name, period in changed)
            + " has changed since it was reconciled; nothing raised. Run `fin reconcile "
            f"{company}` again and take the ids from it"
        )
    return [found[i] for i in ids]


def line_rupees(line: dict[str, Any]) -> Any:
    """The line's difference in rupees; None for a foreign-currency line with no rupee value.
    The one figure the query's amount, its count and value per kind, the export and the golden
    checks all use."""
    if line["amount_inr"] is not None:
        return line["amount_inr"]
    return line["difference"] if (line["currency"] or "INR") == "INR" else None


def kind_totals(
    lines: list[dict[str, Any]], label: Callable[[dict[str, Any]], str]
) -> dict[str, list[Any]]:
    """label -> [count, value]: the lines' rupees added up without their signs (lines with no
    rupee value add nothing; the value is None when none of the label's lines has one)."""
    totals: dict[str, list[Any]] = {}
    for line in lines:
        entry = totals.setdefault(label(line), [0, None])
        entry[0] += 1
        if (value := line_rupees(line)) is not None:
            entry[1] = (entry[1] or 0) + abs(value)
    return totals


def kind_text(count: int, label: str, value: Any) -> str:
    """'3 left_only ₹4,00,000.00' (or 'with no rupee value')."""
    return f"{count} {label} {rupees(value) if value is not None else 'with no rupee value'}"


def summary(con: duckdb.DuckDBPyConnection, query_id: int) -> str:
    """'3 left_only ₹4,00,000.00; 1 difference ₹50,000.00': count and value per kind."""
    lines = fetch_dicts(
        con,
        "SELECT i.* FROM query_items q JOIN recon_items i USING (item_id) WHERE q.query_id = ? "
        "ORDER BY i.item_id",
        [query_id],
    )
    totals = kind_totals(lines, lambda line: line["kind"])
    return "; ".join(kind_text(n, kind, value) for kind, (n, value) in sorted(totals.items()))


def _amount(lines: list[dict[str, Any]]) -> Any:
    values = [line_rupees(line) for line in lines]
    return None if any(v is None for v in values) else sum(abs(v) for v in values)


def raise_from_items(
    run: Run,
    company: str,
    ids: list[int],
    question: str,
    recon: tuple[str, str, str | None] | None = None,
) -> tuple[dict[str, Any], str]:
    """A draft query (origin 'recon') for the lines (`recon`: every line `waiting` in that name,
    period and party instead of `ids`), and its count and value per kind. E841 for an
    unknown or stale line, E842 for a line that cannot be raised or lines of several periods."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        ids = waiting(con, engagement, *recon) if recon else ids
        lines = _lines(con, run.root, company, engagement, ids)
        bad = [
            f"#{line['item_id']}"
            for line in lines
            if not line["needs_query"]
            or (line["query_id"] is not None and line["query_status"] != "withdrawn")
        ]
        if bad:
            raise ReconItemNotQueryable(
                f"lines {', '.join(bad)} cannot be raised: only a difference at or above the "
                "threshold that is not in a query yet can be (matched, not reconciled, "
                "unmapped, roll-up and below-threshold lines cannot); nothing raised"
            )
        periods = sorted({line["period"] for line in lines})
        if len(periods) > 1:
            raise ReconItemNotQueryable(
                f"the lines are of several periods ({', '.join(periods)}); raise one query per "
                "period. Nothing raised"
            )
        sources = [
            part
            for line in lines[:SHOWN]
            for part in (line["left_source"], line["right_source"])
            if part
        ]
        more = f"; and {len(lines) - SHOWN} more lines" if len(lines) > SHOWN else ""
        query = draft_in(
            run,
            company,
            con,
            engagement,
            {
                "origin": "recon",
                "finding_id": None,
                "period": periods[0],
                "scope": "standalone",
                "question": question,
                "amount": _amount(lines),
                "sources": "; ".join(dict.fromkeys(sources)) + more,
            },
        )
        con.execute(
            "UPDATE recon_items SET query_id = ? WHERE list_contains(?::INTEGER[], item_id)",
            [query["query_id"], ids],
        )
        con.execute(
            "INSERT INTO query_items (query_id, item_id) SELECT ?, unnest(?::INTEGER[])",
            [query["query_id"], ids],
        )
        return query, summary(con, query["query_id"])

"""Saving a D4 reconciliation run (`recon_runs`, `recon_items`) and finding its lines again.

A run is one row per name and period, with the hash of what it compared (`base.input_hash`) so gate
G2 can tell when it must run again. fin drafts no query for these lines: lines at or above the
threshold are marked `needs_query`, Claude groups them into issues (`fin query raise --items`,
`fin.reconcile.items`) and the user approves them. A line that was in a query in an earlier run of
the same name and period, with the same level, key, kind and amounts (and the query not
withdrawn), is in that query again; a changed line is not, so it needs a new one. A carried line
replaces the earlier run's line in the query (`query_items`), so the query counts it once.

A line that is not carried stays in its query as the earlier run had it: the query holds a
superseded line (`superseded`). The run lists each with the line now in its place (or none), for
the user to withdraw the query and raise it again; fin changes no query itself, and
`fin query export` refuses a query that holds one (E862).
"""

from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.conn import reads_file, remembered, utcnow
from fin.db.rows import fetch_dicts, insert_rows
from fin.diligence.engagement import rupees
from fin.playbook import values
from fin.reconcile.base import (
    DETAIL_LEVELS,
    NOT_TESTED,
    QUERIED_KINDS,
    ZERO,
    Computed,
    input_hash,
    make_line,
    needs_query,
)

COLUMNS = (
    "kind", "level", "key", "note", "account", "ledger", "left_amount", "right_amount",
    "difference", "left_source", "right_source",
)  # fmt: skip
EXTRA = ("match_pass", "currency", "amount_inr", "party", "line_date")
TOTAL = "differences below the threshold"
CARRIED = ("level", "key", "kind", "left_amount", "right_amount", "amount_inr")
"""What an earlier run's line and a new one must share for the new one to be in its query."""
Run_ = tuple[int, str, str, Any]
Lines_ = tuple[list[list[Any]], dict[str, Any]]


def latest_runs(con: duckdb.DuckDBPyConnection, engagement_id: int) -> dict[tuple[str, str], Run_]:
    """The latest run of each name and period of the engagement: (recon_id, input_hash, run_id,
    created_at) by (name, period), read in one query once per state of the database
    (`fin.db.conn.remembered`)."""

    def read() -> dict[tuple[str, str], Run_]:
        rows = con.execute(
            "SELECT name, period, recon_id, input_hash, run_id, created_at FROM recon_runs "
            "WHERE engagement_id = ? QUALIFY row_number() OVER "
            "(PARTITION BY name, period ORDER BY recon_id DESC) = 1",
            [engagement_id],
        ).fetchall()
        return {(row[0], row[1]): (row[2], row[3], row[4], row[5]) for row in rows}

    return remembered(con, ("latest runs", engagement_id), read)


def latest_run(
    con: duckdb.DuckDBPyConnection, engagement_id: int, name: str, period: str
) -> tuple[int, str] | None:
    """(recon_id, input_hash) of the latest run of the name for the period."""
    found = latest_runs(con, engagement_id).get((name, period))
    return None if found is None else (found[0], found[1])


NONE: dict[str, Any] = {"fx": 0, "not_reconciled": 0, "untested": None}
_LINES = """
SELECT r.recon_id, concat_ws(' ', i.level, i.key), i.kind, i.difference, i.query_id,
    (SELECT status = 'withdrawn' FROM accountant_queries q WHERE q.query_id = i.query_id),
    i.needs_query, CASE WHEN i.level = 'coverage' AND i.key = '{untested}' THEN i.note END
FROM recon_runs r LEFT JOIN recon_items i ON i.recon_id = r.recon_id
    AND (i.needs_query OR i.kind IN ('fx', 'not_reconciled'))
WHERE {runs}
ORDER BY r.recon_id, i.item_id
"""
_LATEST = (
    "r.recon_id IN (SELECT max(recon_id) FROM recon_runs GROUP BY engagement_id, name, period)"
)


def _lines(con: duckdb.DuckDBPyConnection, runs: str, params: list[Any]) -> dict[int, Lines_]:
    """Per run: its lines that need a query, with their query and whether it is withdrawn, its fx
    and not reconciled counts, and why it tested nothing (`base.NOT_TESTED`), if so."""
    found: dict[int, Lines_] = {}
    for recon_id, line, kind, difference, query_id, withdrawn, needs, untested in con.execute(
        _LINES.format(runs=runs, untested=NOT_TESTED), params
    ).fetchall():
        lines = found.setdefault(recon_id, ([], dict(NONE)))
        lines[1]["untested"] = lines[1]["untested"] or untested
        if needs:
            lines[0].append([line, kind, difference, query_id, withdrawn])
        elif kind in lines[1]:
            lines[1][kind] += 1
    return found


def _of(con: duckdb.DuckDBPyConnection, recon_id: int) -> Lines_:
    """`_lines` of a run. On a read-only connection every latest run's are read in one query once
    per state of the database (`fin.db.conn.remembered`); an earlier run's, or any on a write
    connection (whose uncommitted rows may change), on its own."""
    latest = (
        remembered(con, ("latest lines",), lambda: _lines(con, _LATEST, []), shared=True)
        if reads_file(con)
        else {}
    )
    found = latest.get(recon_id)
    if found is None:
        found = _lines(con, "r.recon_id = ?", [recon_id]).get(recon_id)
    return found if found is not None else ([], NONE)


def open_lines(con: duckdb.DuckDBPyConnection, recon_id: int) -> int:
    """Lines of the run that need a query and are in none (or only in a withdrawn one)."""
    return sum(1 for row in _of(con, recon_id)[0] if row[3] is None or row[4])


def kind_counts(con: duckdb.DuckDBPyConnection, recon_id: int) -> tuple[int, int]:
    """(fx lines that need no query, not reconciled lines) of the run."""
    counts = _of(con, recon_id)[1]
    return counts["fx"], counts["not_reconciled"]


def untested(con: duckdb.DuckDBPyConnection, recon_id: int) -> str | None:
    """Why the run tested none of its lines; None when it tested some."""
    return _of(con, recon_id)[1]["untested"]


def query_rows(con: duckdb.DuckDBPyConnection, recon_id: int | None) -> list[list[Any]]:
    """What gates G2 and G3 hash of a run: its lines that need a query, by what they are and not by
    the run's ids, with their query and whether it is withdrawn. Empty without a run."""
    if recon_id is None:
        return []
    return _of(con, recon_id)[0]


def superseded(
    con: duckdb.DuckDBPyConnection,
    engagement_id: int,
    *,
    name: str | None = None,
    period: str | None = None,
    query_ids: list[int] | None = None,
) -> list[dict[str, Any]]:
    """The lines held by a query that is not withdrawn or closed and that are not in the latest run
    of their reconciliation (a later run did not carry them: they changed or are gone), with the
    line of the same level and key in the latest run (`now_*`, NULL when it has none). Filtered by
    name and period, or by query ids."""
    return fetch_dicts(
        con,
        "WITH latest AS (SELECT name, period, max(recon_id) AS recon_id FROM recon_runs "
        "WHERE engagement_id = $e GROUP BY name, period) "
        "SELECT qi.query_id, q.status, i.item_id, r.name, r.period, i.level, i.key, i.kind, "
        "i.currency, i.left_amount, i.right_amount, i.difference, n.item_id AS now_item_id, "
        "n.kind AS now_kind, n.currency AS now_currency, n.left_amount AS now_left, "
        "n.right_amount AS now_right, "
        "n.difference AS now_difference FROM query_items qi "
        "JOIN accountant_queries q ON q.query_id = qi.query_id "
        "AND q.status NOT IN ('withdrawn', 'closed') "
        "JOIN recon_items i ON i.item_id = qi.item_id JOIN recon_runs r ON r.recon_id = i.recon_id "
        "JOIN latest l ON l.name = r.name AND l.period = r.period "
        "LEFT JOIN recon_items n ON n.recon_id = l.recon_id "
        "AND n.level IS NOT DISTINCT FROM i.level AND n.key IS NOT DISTINCT FROM i.key "
        "WHERE r.engagement_id = $e AND r.recon_id <> l.recon_id "
        "AND ($name IS NULL OR r.name = $name) AND ($period IS NULL OR r.period = $period) "
        "AND ($all OR list_contains(CAST($ids AS BIGINT[]), qi.query_id)) "
        "ORDER BY qi.query_id, i.item_id",
        {
            "e": engagement_id, "name": name, "period": period, "all": query_ids is None,
            "ids": query_ids or [],
        },
    )  # fmt: skip


STALE = """
SELECT q.query_id FROM accountant_queries q
JOIN recon_items i ON i.query_id = q.query_id JOIN recon_runs r USING (recon_id)
WHERE q.engagement_id = $e AND q.status IN ('draft', 'approved')
    AND ($name IS NULL OR r.name = $name) AND ($period IS NULL OR r.period = $period)
GROUP BY q.query_id HAVING NOT bool_or(EXISTS (
    SELECT 1 FROM recon_runs l WHERE l.recon_id = (SELECT max(m.recon_id) FROM recon_runs m
        WHERE m.engagement_id = $e AND m.name = r.name AND m.period = r.period)
    AND (l.recon_id = r.recon_id OR (l.name = 'tb_vs_statements' AND l.unmapped > 0))))
"""


def stale_queries(
    con: duckdb.DuckDBPyConnection,
    engagement_id: int,
    name: str | None = None,
    period: str | None = None,
) -> list[int]:
    """The draft and approved queries that hold a line their reconciliation's latest run no longer
    has as it was. A trial balance run with an unmapped ledger drafts nothing, so it makes none
    stale."""
    params = {"e": engagement_id, "name": name, "period": period}
    gone = {row[0] for row in con.execute(STALE, params).fetchall()}
    held = superseded(con, engagement_id, name=name, period=period)
    return sorted(gone | {x["query_id"] for x in held if x["status"] in ("draft", "approved")})


def _earlier_queries(
    con: duckdb.DuckDBPyConnection, engagement_id: int, name: str, period: str
) -> dict[tuple[Any, ...], int]:
    """The query (not withdrawn) each line of the earlier runs of the name and period is in, by the
    line's CARRIED columns; the latest run's when several have it."""
    rows = con.execute(
        f"SELECT i.query_id, {', '.join(f'i.{c}' for c in CARRIED)} FROM recon_items i "
        "JOIN recon_runs r USING (recon_id) "
        "JOIN accountant_queries q ON q.query_id = i.query_id AND q.status <> 'withdrawn' "
        "WHERE r.engagement_id = ? AND r.name = ? AND r.period = ? ORDER BY r.recon_id, i.item_id",
        [engagement_id, name, period],
    ).fetchall()
    return {tuple(row[1:]): row[0] for row in rows}


def _carry(con: duckdb.DuckDBPyConnection, recon_id: int, result: tuple[int, str, str]) -> None:
    """Put the run's lines in their queries in place of the earlier runs' lines of their level and
    key (a line of the same run is never taken out). `result`: engagement_id, name, period."""
    con.execute(
        "DELETE FROM query_items WHERE (query_id, item_id) IN (SELECT n.query_id, i.item_id "
        "FROM recon_items n JOIN recon_items i ON i.level = n.level AND i.key = n.key "
        "JOIN recon_runs r ON r.recon_id = i.recon_id WHERE n.recon_id = $1 "
        "AND n.query_id IS NOT NULL AND i.recon_id <> $1 "
        "AND r.engagement_id = $2 AND r.name = $3 AND r.period = $4)",
        [recon_id, *result],
    )
    con.execute(
        "INSERT INTO query_items (query_id, item_id) SELECT query_id, item_id FROM recon_items "
        "WHERE recon_id = ? AND query_id IS NOT NULL",
        [recon_id],
    )


def insert_run(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    period: str,
    computed: Computed,
    compared: str,
) -> int:
    """Insert the `recon_runs` row of a run of `name` for the period, with `compared`, the hash of
    what it compared (in the caller's transaction). Returns its recon_id."""
    new = con.execute(
        "INSERT INTO recon_runs (engagement_id, name, period, scope, left_file_id, right_file_id, "
        "threshold, input_hash, unmapped, as_of, due_days, run_id, created_at) "
        "VALUES (?, ?, ?, 'standalone', ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING recon_id",
        [
            engagement["engagement_id"], name, period, computed.left_file_id,
            computed.right_file_id, values.query_threshold(con), compared, computed.unmapped,
            computed.as_of, computed.due_days, run.run_id, utcnow(),
        ],
    ).fetchone()  # fmt: skip
    assert new is not None
    return new[0]


def insert_lines(
    con: duckdb.DuckDBPyConnection, recon_id: int, lines: list[dict[str, Any]]
) -> None:
    """Insert the run's lines in order (their needs_query and query_id set) into `recon_items`,
    and set each line's item_id; a column a line does not have is NULL."""
    ids = con.execute("SELECT nextval('recon_items_seq') FROM range(?)", [len(lines)]).fetchall()
    columns = ("item_id", "needs_query", "query_id", *COLUMNS, *EXTRA)
    rows = []
    for number, (line, (item_id,)) in enumerate(zip(lines, ids, strict=True), start=1):
        line["item_id"] = item_id
        rows.append([recon_id, number, *(line.get(c) for c in columns)])
    insert_rows(con, "recon_items", rows, ", ".join(("recon_id", "item_no", *columns)))


def _insert_matches(
    con: duckdb.DuckDBPyConnection, recon_id: int, lines: list[dict[str, Any]]
) -> None:
    """The bank and invoice rows behind each line (`match_lines`), each once per line."""
    rows = {
        (recon_id, number, m["side"], *m["key"]): (
            m["party"], m["day"], m["reference"], m["currency"], m["amount"], m["amount_inr"],
        )
        for number, line in enumerate(lines, start=1)
        for m in reversed(line.get("match_lines", []))
    }  # fmt: skip
    insert_rows(con, "recon_match_lines", [key + rest for key, rest in rows.items()])


def small_lines(lines: list[dict[str, Any]], threshold: Any) -> list[dict[str, Any]]:
    """The run's lines below the threshold that `_below` adds up: rupee differences at a detail
    level that need no query of their own. The query export finds them again with this."""
    return [
        x for x in lines
        if x["level"] in DETAIL_LEVELS and x["kind"] in QUERIED_KINDS and not x["needs_query"]
        and x["difference"] is not None and abs(x["difference"]) < threshold
        and (x.get("currency") or "INR") == "INR"
    ]  # fmt: skip


def _below(lines: list[dict[str, Any]], threshold: Any) -> list[dict[str, Any]]:
    """One line for the differences below the threshold when those of a side, without their signs,
    add up to it or more (their net would hide opposite ones), or their net does. A line only on
    one side is that side's, any other the side's that is larger. It is queried like any line."""
    small = small_lines(lines, threshold)
    first = second = net = ZERO
    for x in small:
        difference = x["difference"]
        net += difference
        if x["kind"] == "left_only" or (x["kind"] != "right_only" and difference > 0):
            first += abs(difference)
        else:
            second += abs(difference)
    if not small or max(first, second, abs(net)) < threshold:
        return []
    left, right = (
        sum((x[s] or ZERO for x in small), ZERO) for s in ("left_amount", "right_amount")
    )
    sources = (next((x[s] for x in small if x[s]), None) for s in ("left_source", "right_source"))
    note = (
        f"{len(small)} lines, each below the threshold and listed, added up; without their signs "
        f"{rupees(first)} only or more in the first source, {rupees(second)} in the second"
    )
    line = make_line("total", TOTAL, left, right, *sources, kind="difference", note=note)
    return [line | {"needs_query": True}]


def save(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    period: str,
    computed: Computed,
    total: bool = False,
) -> dict[str, Any]:
    """Record the run and its lines (in the caller's transaction), with `total` and a line for the
    differences below the threshold (`_below`). Returns the result: recon_id,
    name, period, threshold, the lines (with item_id, needs_query, query_id) and the unmapped
    count."""
    engagement_id, threshold = engagement["engagement_id"], values.query_threshold(con)
    recon_id = insert_run(
        run, con, engagement, name, period, computed, input_hash(computed, threshold)
    )
    earlier = _earlier_queries(con, engagement_id, name, period)
    lines = [dict(line) for line in computed.lines]
    for line in lines:
        line["needs_query"] = line.get("needs_query", needs_query(line, threshold))
    if total:
        lines += _below(lines, threshold)
    for line in lines:
        line["query_id"] = (
            earlier.get(tuple(line.get(c) for c in CARRIED)) if line["needs_query"] else None
        )
    insert_lines(con, recon_id, lines)
    _insert_matches(con, recon_id, lines)
    _carry(con, recon_id, (engagement_id, name, period))
    return {
        "recon_id": recon_id,
        "name": name,
        "period": period,
        "threshold": threshold,
        "unmapped": computed.unmapped,
        "lines": lines,
        "superseded": superseded(con, engagement_id, name=name, period=period),
    }

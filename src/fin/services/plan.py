"""`fin plan <co>` (SPEC-23 row 2): per company, what applies, what ran and what is stale, for the
agent before it runs anything, and for the Engagement screen.

For each reconciliation (tb_vs_statements and the D4 to SPEC-22 ones), the recast, each confirmed
saved compare check (`check:<name>`, SPEC-23 row 5), and each forensic test and saved flag check,
per period of the open engagement: `applies` (its inputs are loaded, it has not
run), `cannot run` (and what it needs), `ran` (when, which run, on which input hash) or `stale`
(the data, a rule or a setting it reads changed since it ran). Then each gate's state and the
value and source of every playbook rule (`fin.playbook.resolve`). It reuses each
reconciliation's `applies` and input hash and the gate hash logic; it never runs, records or
approves anything.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import RecastCannotRun, ReconCannotRun, SavedCheckFailed
from fin.audit.logger import Run
from fin.checks.sql import Lines
from fin.diligence import gates, recon
from fin.diligence.engagement import company_database
from fin.forensic.status import state_text, status_rows
from fin.playbook.resolve import every_rule
from fin.reconcile import RECONCILIATIONS, periods_of, recast, saved_checks
from fin.reconcile.base import input_hash

LATEST = (
    "SELECT recon_id, input_hash, run_id, created_at FROM recon_runs "
    "WHERE engagement_id = ? AND name = ? AND period = ? ORDER BY recon_id DESC LIMIT 1"
)
NOT_LOADED = "its inputs for the period are not loaded"
CANNOT_RUN = "cannot run"

Now = Callable[[], tuple[str | None, str | None]]


def _state(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    period: str,
    now: Now,
) -> dict[str, Any]:
    """One row: `now` gives (the input hash a run made now would have, or None and what it
    needs)."""
    current, needs = now()
    row = con.execute(LATEST, [engagement["engagement_id"], name, period]).fetchone()
    out: dict[str, Any] = {"name": name, "period": period, "needs": needs}
    if row is None:
        return out | {"state": "applies" if current else CANNOT_RUN}
    ran = {"recon_id": row[0], "input_hash": row[1], "run_id": row[2], "ran_at": row[3]}
    return out | ran | {"state": "ran" if row[1] == current else "stale"}


def _reconciliation(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], name: str, period: str
) -> Now:
    compute, applies = RECONCILIATIONS[name]

    def now() -> tuple[str | None, str | None]:
        if not applies(con, engagement, period):
            return None, NOT_LOADED
        try:
            computed = compute(con, company, engagement, period)
        except ReconCannotRun as error:
            return None, error.message
        return input_hash(computed, engagement["query_threshold"]), None

    return now


def _statements(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> Now:
    def now() -> tuple[str | None, str | None]:
        if period not in engagement["periods"].split(","):
            return None, "an annual period (the stub has no audited statement)"
        if not recon.trial_balance(con, engagement["engagement_id"], period):
            return None, "a loaded trial balance"
        if not recon.statement_figures(con, period):
            return None, "audited standalone statement figures"
        return str(recon.input_hash(con, engagement, period)), None

    return now


def _recast(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    engagement: dict[str, Any],
    period: str,
) -> Now:
    def now() -> tuple[str | None, str | None]:
        try:
            current = recast.current_hash(con, root, company, engagement, period)
        except RecastCannotRun as error:
            return None, error.message
        return (current, None) if current else (None, "a loaded sales register for the period")

    return now


def _check(found: Lines | str, engagement: dict[str, Any], period: str) -> Now:
    """A saved compare check's state for the period from its lines now, run once for every period
    (`found`: the lines, or the message of the E721 it failed with)."""

    def now() -> tuple[str | None, str | None]:
        if isinstance(found, str):
            return None, found
        if not found.get(period):
            return None, "a row of the check for the period"
        computed = saved_checks.computed(found, period)
        return input_hash(computed, engagement["query_threshold"]), None

    return now


def reconciliations(
    con: duckdb.DuckDBPyConnection, root: Path, company: str, engagement: dict[str, Any]
) -> list[dict[str, Any]]:
    """Every reconciliation, the recast and the saved compare checks, per period they can
    cover."""
    rows = []
    for period in periods_of(engagement):
        rows.append(
            _state(con, engagement, recon.NAME, period, _statements(con, engagement, period))
        )
        for name in RECONCILIATIONS:
            now = _reconciliation(con, company, engagement, name, period)
            rows.append(_state(con, engagement, name, period, now))
    for period in engagement["periods"].split(","):
        now = _recast(con, root, company, engagement, period)
        rows.append(_state(con, engagement, recast.NAME, period, now))
    for name in saved_checks.names(con, root):
        try:
            found: Lines | str = saved_checks.lines(con, root, name)
        except SavedCheckFailed as error:
            found = error.message
        for period in periods_of(engagement):
            rows.append(_state(con, engagement, name, period, _check(found, engagement, period)))
    return rows


def _forensic(row: dict[str, Any]) -> dict[str, Any]:
    state = {"not_run": "not run", "cannot_run": CANNOT_RUN, "stale": "stale", "too_few": "too few"}
    out = {"name": row["test"], "period": row["period"], "state": state.get(row["state"], "ran")}
    return out | {
        "text": state_text(row),
        "needs": row.get("needs"),
        "run_id": row.get("run_id"),
        "ran_at": row.get("ran_at"),
    }


def plan(run: Run, company: str) -> dict[str, Any]:
    """The plan of the company's open engagement. E001 without a database, E803 without an open
    engagement."""
    with company_database(run, company) as con:
        ctx = gates.context(con, run.root, company)
        engagement = ctx.engagement
        recs = reconciliations(con, run.root, company, engagement)
        forensic = [_forensic(r) for r in status_rows(con, run.root, company, engagement)]
        gate_rows = [
            {"gate": g["gate"], "title": g["title"], "state": g["state"], "reason": g["reason"]}
            for g in gates.evaluate(ctx)
        ]
    rules = [
        {"rule": r.rule, "value": r.shown, "source": r.source}
        for r in every_rule(run.root, company)
    ]
    return {
        "company": company,
        "engagement_id": engagement["engagement_id"],
        "periods": periods_of(engagement),
        "reconciliations": recs,
        "forensic": forensic,
        "gates": gate_rows,
        "rules": rules,
    }


def format_plan(data: dict[str, Any]) -> list[str]:
    """The plan as text: a line per reconciliation and test per period, then gates and rules."""
    lines = [f"{data['company']}: engagement {data['engagement_id']}, {', '.join(data['periods'])}"]
    lines.append("reconciliations and the recast:")
    for row in data["reconciliations"]:
        lines.append(f"  {row['name']} {row['period']}: {said(row)}")
    lines.append("forensic tests:")
    lines += [f"  {row['name']} {row['period']}: {row['text']}" for row in data["forensic"]]
    lines.append("gates:")
    for gate in data["gates"]:
        reason = f" ({gate['reason']})" if gate["reason"] else ""
        lines.append(f"  {gate['gate']} {gate['title']}: {gate['state']}{reason}")
    lines.append("rules:")
    lines += [f"  {r['rule']} = {r['value']} ({r['source']})" for r in data["rules"]]
    return lines


def said(row: dict[str, Any]) -> str:
    """A reconciliation row's state in words: what it needs, when it ran, or that it applies."""
    if row["state"] == CANNOT_RUN:
        return f"cannot run: needs {row['needs']}"
    if row["state"] in ("ran", "stale"):
        when = f"ran {row['ran_at']:%Y-%m-%d %H:%M} (run {row['run_id']})"
        return when if row["state"] == "ran" else f"stale: data or rules changed since it {when}"
    return "applies: not run yet"

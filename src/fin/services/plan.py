"""The plan of the open engagement (SPEC-23 row 2): what applies, what ran and what is stale, for
the agent before it runs anything (`fin status`, `fin.services.state`).

For each reconciliation (`fin.reconcile.RECONCILIATIONS`, tb_vs_statements among them), the
recast, each confirmed saved compare check (`check:<name>`, SPEC-23 row 5), and each forensic test
and saved flag check, per period of the open engagement: `applies` (its inputs are loaded, it has
not run), `cannot run` (and what it needs), `ran` (when, which run, on which input hash) or `stale`
(the data, a rule or a setting it reads changed since it ran). It reuses each reconciliation's
`applies` and input hash; it never runs, records or approves anything. The gates' states and the
rules are in `fin status` beside it (`fin.status`, `fin.services.memory`)."""

from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin import reconcile
from fin.audit.errors import RecastCannotRun, SavedCheckFailed
from fin.audit.logger import Run
from fin.checks.sql import Lines
from fin.diligence import gates, unavailable
from fin.diligence.engagement import company_database
from fin.forensic.status import state_text, status_rows
from fin.playbook import values
from fin.reconcile import RECONCILIATIONS, periods_of, recast, saved_checks, store
from fin.reconcile.base import input_hash

NOT_LOADED = "its inputs for the period are not loaded"
CANNOT_RUN = "cannot run"
NOT_RUN = "not run"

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
    row = store.latest_runs(con, engagement["engagement_id"]).get((name, period))
    out: dict[str, Any] = {"name": name, "period": period, "needs": needs}
    if row is None:
        return out | {"state": "applies" if current else CANNOT_RUN}
    ran = {"recon_id": row[0], "input_hash": row[1], "run_id": row[2], "ran_at": row[3]}
    return out | ran | {"state": "ran" if row[1] == current else "stale"}


def _reconciliation(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], name: str, period: str
) -> Now:
    def state() -> tuple[str | None, str | None]:
        if not reconcile.applies(con, engagement, name, period):
            return None, NOT_LOADED
        current, error = reconcile.now(con, company, engagement, name, period)
        return (None, error.message) if error is not None else (current, None)

    return state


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


def _check(found: Lines | str, threshold: Decimal, period: str) -> Now:
    """A saved compare check's state for the period from its lines now, run once for every period
    (`found`: the lines, or the message of the E721 it failed with)."""

    def now() -> tuple[str | None, str | None]:
        if isinstance(found, str):
            return None, found
        if not found.get(period):
            return None, "a row of the check for the period"
        computed = saved_checks.computed(found, period)
        return input_hash(computed, threshold), None

    return now


def reconciliations(
    con: duckdb.DuckDBPyConnection, root: Path, company: str, engagement: dict[str, Any]
) -> list[dict[str, Any]]:
    """Every reconciliation, the recast and the saved compare checks, per period they can
    cover."""
    rows = []
    for period in periods_of(engagement):
        for name in RECONCILIATIONS:
            now = _reconciliation(con, company, engagement, name, period)
            rows.append(_state(con, engagement, name, period, now))
    for period in engagement["periods"].split(","):
        now = _recast(con, root, company, engagement, period)
        rows.append(_state(con, engagement, recast.NAME, period, now))
    threshold = values.query_threshold(con)
    for name in saved_checks.names(con, root):
        try:
            found: Lines | str = saved_checks.lines(con, root, name)
        except SavedCheckFailed as error:
            found = error.message
        for period in periods_of(engagement):
            rows.append(_state(con, engagement, name, period, _check(found, threshold, period)))
    return rows


def _forensic(row: dict[str, Any]) -> dict[str, Any]:
    state = {"not_run": NOT_RUN, "cannot_run": CANNOT_RUN, "stale": "stale", "too_few": "too few"}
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
        gaps = unavailable.in_force(con, engagement["engagement_id"])
        forensic = [_forensic(r) for r in status_rows(con, run.root, company, engagement)]
    return {
        "company": company,
        "engagement_id": engagement["engagement_id"],
        "periods": periods_of(engagement),
        "not_available": unavailable.summary(gaps),
        "reconciliations": recs,
        "forensic": forensic,
    }


def format_plan(data: dict[str, Any], full: bool = True) -> list[str]:
    """The plan as text: a line per reconciliation, the recast and each test per period, or without
    `full` a line per state (`grouped`)."""
    gaps = [data["not_available"]] if data["not_available"] else []
    if not full:
        return [*gaps, *_short(data)]
    lines = [*gaps, "reconciliations and the recast:"]
    for row in data["reconciliations"]:
        lines.append(f"  {row['name']} {row['period']}: {said(row)}")
    lines.append("forensic tests:")
    lines += [f"  {row['name']} {row['period']}: {row['text']}" for row in data["forensic"]]
    return lines


def _short(data: dict[str, Any]) -> list[str]:
    """The plan in a few lines: the reconciliations by state, those that cannot run as names only,
    and how many forensic tests are in each state."""
    named: dict[str, dict[str, list[str]]] = {}
    for row in data["reconciliations"]:
        named.setdefault(row["state"], {}).setdefault(row["name"], []).append(row["period"])
    cannot = ", ".join(sorted(named.pop(CANNOT_RUN, {})))
    lines = [f"  {state}: {', '.join(_named(names))}" for state, names in sorted(named.items())]
    lines += [f"  cannot run for one or more periods: {cannot}"] if cannot else []
    tests = Counter(row["state"] for row in data["forensic"])
    counts = ", ".join(f"{state} {n}" for state, n in sorted(tests.items())) or "none"
    return [
        "reconciliations and the recast (`--full`: what each needs):",
        *lines,
        f"forensic tests (`fin forensic status` lists each): {counts}",
    ]


def grouped(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The plan in short: under each state in words (and what it needs), the reconciliations and
    tests with it and their periods; the tests not run are only counted (`fin forensic status`
    lists them)."""
    recs: dict[str, dict[str, list[str]]] = {}
    for row in data["reconciliations"]:
        state = said(row) if row["state"] == CANNOT_RUN else row["state"]
        recs.setdefault(state, {}).setdefault(row["name"], []).append(row["period"])
    tests: dict[str, dict[str, list[str]]] = {}
    for row in data["forensic"]:
        tests.setdefault(row["text"], {}).setdefault(row["name"], []).append(row["period"])
    waiting = sum(len(periods) for periods in tests.pop(NOT_RUN, {}).values())
    found: dict[str, Any] = {state: _named(names) for state, names in tests.items()}
    if waiting:
        found[NOT_RUN] = waiting
    return {
        "not_available": data["not_available"],
        "reconciliations": {state: _named(names) for state, names in recs.items()},
        "forensic": found,
    }


def _named(names: dict[str, list[str]]) -> list[str]:
    return [f"{name} {' '.join(periods)}" for name, periods in names.items()]


def said(row: dict[str, Any]) -> str:
    """A reconciliation row's state in words: what it needs, when it ran, or that it applies."""
    if row["state"] == CANNOT_RUN:
        return f"cannot run: needs {row['needs']}"
    if row["state"] in ("ran", "stale"):
        when = f"ran {row['ran_at']:%Y-%m-%d %H:%M} (run {row['run_id']})"
        return when if row["state"] == "ran" else f"stale: data or rules changed since it {when}"
    return "applies: not run yet"

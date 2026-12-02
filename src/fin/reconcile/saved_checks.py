"""Saved compare checks in `fin reconcile` (SPEC-23 row 5): each confirmed compare check of the
company (`fin.checks`) runs as reconciliation `check:<name>`, its lines (level `check`)
stored like any reconciliation's (`store.save`) and raised with `fin query raise --items`.
Differences are queried, never fixed. A check is not required by gate G2 (reading R5): G2 reads
`RECONCILIATIONS` only. A check applies to a period when either SELECT returns a row for it.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import (
    MaskedTableRead,
    ReconCannotRun,
    SavedCheckFailed,
    SavedCheckInvalid,
    SavedCheckUnknown,
)
from fin.audit.logger import Run
from fin.checks.sql import Lines, compare_lines
from fin.checks.store import PREFIX, confirmed, find
from fin.db.conn import transaction
from fin.diligence.engagement import company_database, require_open
from fin.playbook import values
from fin.reconcile import periods_of, store
from fin.reconcile.base import Computed, input_hash
from fin.reconcile.format import format_result


def names(con: duckdb.DuckDBPyConnection, root: Path | None) -> list[str]:
    """The company's confirmed compare checks, as reconciliation names (`check:<name>`)."""
    return [PREFIX + check["name"] for check in confirmed(con, root, "compare")]


def lines(con: duckdb.DuckDBPyConnection, root: Path | None, name: str) -> Lines:
    """period -> the check's lines now. E722 for a check the company does not run; E721 when it
    fails."""
    check = find(con, root, name)
    try:
        return compare_lines(con, check)
    except (SavedCheckInvalid, MaskedTableRead) as exc:
        raise SavedCheckFailed(f"saved check {name} failed to run: {exc.message}") from exc


def computed(found: Lines, period: str) -> Computed:
    """A period's lines as a reconciliation's computed result (a check reads no one file)."""
    return Computed(lines=found.get(period, []), left_file_id=None, right_file_id=None)


def current_hash(
    con: duckdb.DuckDBPyConnection, root: Path | None, name: str, period: str
) -> str | None:
    """The input hash a run of the check for the period would have now; None when it cannot run."""
    try:
        found = lines(con, root, name)
    except (SavedCheckFailed, SavedCheckUnknown):
        return None
    return input_hash(computed(found, period), values.query_threshold(con))


def run_check(run: Run, company: str, name: str, period: str | None) -> list[dict[str, Any]]:
    """Run the check for the period (default: every period it returns a row for), in one
    transaction. E803 without an open engagement; E722 for a check the company does not run;
    E721 when it fails; E840 for a period not in the engagement or with no row of the check. The
    company database is backed up first."""
    with company_database(run, company, write=True) as con:
        return run_on(run, company, con, name, period)


def run_on(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, name: str, period: str | None
) -> list[dict[str, Any]]:
    """`run_check` on an open write connection: its own transaction, committed or rolled back."""
    with transaction(con):
        engagement = require_open(con, company)
        periods = periods_of(engagement)
        if period is not None and period not in periods:
            raise ReconCannotRun(
                f"{period} is not a period of {company}'s open engagement ({', '.join(periods)}); "
                "nothing recorded"
            )
        found = lines(con, run.root, name)
        chosen = [p for p in periods if found.get(p) and period in (None, p)]
        if not chosen:
            where = period or f"a period of the open engagement ({', '.join(periods)})"
            raise ReconCannotRun(f"{company}: {name} returns no row for {where}; nothing recorded")
        results = [store.save(run, con, engagement, name, p, computed(found, p)) for p in chosen]
    for result in results:
        run.event(
            "reconcile",
            format_result(result).splitlines()[0],
            context={"company": company, "recon_id": result["recon_id"]},
        )
    return results

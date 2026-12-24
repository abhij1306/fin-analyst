"""The files the user says the company does not have (`fin requests not-available`; owner,
2026-12-23): a period's trial balance or Ledger Vouchers, in the user's words.

A record is a row of `unavailable_files`; withdrawing marks it. It counts (`in_force`) while it is
not withdrawn and the engagement has no such file for the period, held ones included: a file loaded
later takes its place. Gate G1 then passes that requirement and prints the words
(`fin.diligence.tb_checks`), and `fin status`, the request list and the report name the gap. What
reads the file still says it is missing: nothing here gives a figure."""

from dataclasses import dataclass
from typing import Any

import duckdb

from fin.actor import is_ai
from fin.audit.errors import RequestItemInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.diligence.engagement import company_database, require_open
from fin.diligence.queries import periods_of

TITLES = {"trial_balance": "trial balance", "ledger_vouchers": "Ledger Vouchers"}
NOT_AVAILABLE = " not available: "


@dataclass(frozen=True)
class Gap:
    kind: str
    period: str
    words: str
    run_id: str

    @property
    def text(self) -> str:
        return f"{self.period}: {TITLES[self.kind]}{NOT_AVAILABLE}{self.words}"


def in_force(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[Gap]:
    """The records that count now, by period and kind."""
    rows = con.execute(
        "SELECT kind, period, words, run_id FROM unavailable_files u WHERE engagement_id = ? "
        "AND withdrawn_at IS NULL AND NOT EXISTS (SELECT 1 FROM source_files s "
        "WHERE s.engagement_id = u.engagement_id AND s.kind = u.kind AND s.period = u.period "
        "AND s.status <> 'superseded') ORDER BY period, kind",
        [engagement_id],
    ).fetchall()
    return [Gap(*row) for row in rows]


def summary(gaps: list[Gap]) -> str | None:
    """The gaps in one line, None when there is none."""
    if not gaps:
        return None
    return f"files the company does not have, as the user said: {'; '.join(g.text for g in gaps)}"


def _refused(said: str) -> RequestItemInvalid:
    return RequestItemInvalid(f"{said}; nothing changed")


def _check(engagement: dict[str, Any], kind: str, period: str) -> None:
    if kind not in TITLES:
        raise _refused(f"kind {kind[:40]!r} is not one of {', '.join(TITLES)}")
    periods = periods_of(engagement)
    if period not in periods:
        raise _refused(f"{period[:40]!r} is not a period of the engagement ({', '.join(periods)})")


def record(run: Run, company: str, kind: str, period: str, words: str, *, actor: str) -> Gap:
    """Record in the user's words that the company has no such file. E884 without words, for an
    unknown kind or period, one already recorded, or a file fin has; E803 without an open
    engagement."""
    said = " ".join(words.split())
    if not said:
        raise _refused("give the user's words: why the file is not available")
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        _check(engagement, kind, period)
        key = [engagement["engagement_id"], kind, period]
        what = f"{period} {TITLES[kind]}"
        if con.execute(
            "SELECT 1 FROM source_files WHERE engagement_id = ? AND kind = ? AND period = ? "
            "AND status <> 'superseded'",
            key,
        ).fetchone():
            raise _refused(f"{what}: a file is loaded, or held by its findings")
        if con.execute(
            "SELECT 1 FROM unavailable_files WHERE engagement_id = ? AND kind = ? AND period = ? "
            "AND withdrawn_at IS NULL",
            key,
        ).fetchone():
            raise _refused(f"{what}: already recorded as not available (--withdraw takes it back)")
        con.execute(
            "INSERT INTO unavailable_files (engagement_id, kind, period, words, actor, "
            "on_request, run_id, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [*key, said, actor, is_ai(actor), run.run_id, utcnow()],
        )
        gap = Gap(kind, period, said, run.run_id)
        run.event("requests", gap.text, context={"company": company})
        return gap


def withdraw(run: Run, company: str, kind: str, period: str, *, actor: str) -> str:
    """Take the record back (the row stays, marked withdrawn); the line that says so. E884 when
    there is none; E803 without an open engagement."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        _check(engagement, kind, period)
        found = con.execute(
            "UPDATE unavailable_files SET withdrawn_by = ?, withdrawn_run_id = ?, "
            "withdrawn_at = ? WHERE engagement_id = ? AND kind = ? AND period = ? "
            "AND withdrawn_at IS NULL RETURNING 1",
            [actor, run.run_id, utcnow(), engagement["engagement_id"], kind, period],
        ).fetchall()
        if not found:
            raise _refused(f"{period} {TITLES[kind]}: not recorded as not available")
        line = f"{period}: {TITLES[kind]}: no longer recorded as not available"
        run.event("requests", line, context={"company": company})
        return line

"""The engagement: one diligence job on one company (`fin engagement open|status|close`).

It holds the annual periods in scope, the optional current-year stub (`fin.diligence.stub`) and
the query threshold, and lives in the company database (table `engagement`,
db/schema/diligence.sql). At most one is open at a time; every other diligence command works on the
open one and stops with E803 when there is none.

Every engagement, query and adjustment added, and every status change, is appended to the audit
table `diligence_events` (`record_event`) in the same unit of work as the change, as `fin.findings`
does for findings. A command that changes them first backs up the company database to
`backups/<run_id>/` (`company_database(write=True)`, once per command), as `fin sql --write` does.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import duckdb

from fin import wording
from fin.audit.errors import (
    CreditTermsInvalid,
    DependencyMissing,
    EngagementState,
    SourcePeriodInvalid,
)
from fin.audit.logger import Run
from fin.backup import backup
from fin.config import load_config
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import open_items
from fin.diligence.stub import UNAUDITED, parse_stub
from fin.paths import company_db_path
from fin.periods import Calendar, calendar_for

QUERY_STATUSES = ("draft", "approved", "sent", "answered", "closed", "withdrawn")
ADJUSTMENT_STATUSES = ("proposed", "accepted", "rejected")
KINDS = {
    "engagement": ("engagement", "engagement_id"),
    "query": ("accountant_queries", "query_id"),
    "adjustment": ("adjustments", "adj_id"),
    "claim": ("management_claims", "claim_id"),
}


def parse_periods(text: str) -> list[str]:
    """'FY24,FY25,FY26' -> ['FY24', 'FY25', 'FY26']: each period once. Raises ValueError
    otherwise. Whether each is a year of the company's calendar is `years_in`'s check."""
    periods = [part.strip().upper() for part in text.split(",") if part.strip()]
    if not periods:
        raise ValueError("give at least one annual period, e.g. FY24,FY25,FY26")
    if len(set(periods)) != len(periods):
        raise ValueError(f"a period is given more than once: {text}")
    return periods


def years_in(periods: list[str], cal: Calendar) -> list[str]:
    """The periods in the calendar's order, each a year of `cal` (`fiscal_periods`: `FY25`, a
    transition year `FY24T`). Raises ValueError otherwise."""
    bad = [p for p in periods if p not in cal.by_label or cal.by_label[p].kind != "year"]
    if bad:
        raise ValueError(
            f"not a year of the company's calendar: {', '.join(bad)} (`fin period list`; e.g. "
            "FY24,FY25,FY26)"
        )
    return sorted(periods, key=lambda p: cal.by_label[p].ordinal)


AMOUNT_LIMIT = Decimal(10) ** 18


def parse_rupees(text: str) -> Decimal:
    """An exact amount in rupees with at most two decimals and less than 10^18 in size (what a
    DECIMAL(20,2) column holds), e.g. '-350000' or '1250.50'. Raises ValueError otherwise
    (nothing is rounded)."""
    try:
        amount = Decimal(text.strip())
    except InvalidOperation as exc:
        raise ValueError(f"{text!r} is not an amount in rupees (e.g. 350000 or -1250.50)") from exc
    if amount.is_finite() and amount.copy_abs() >= AMOUNT_LIMIT:
        raise ValueError(f"{text!r} is too large for an amount in rupees (below 10^18)")
    try:
        exact = amount.is_finite() and amount == amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        exact = False
    if not exact:
        raise ValueError(f"{text!r} is not an amount in rupees with at most two decimals")
    return amount


MISSING = "n/a"


def period_on(day: date, engagement: dict[str, Any], cal: Calendar) -> str | None:
    """The engagement period a date is in: the stub, or an annual period in scope; else None."""
    stub = engagement.get("stub")
    if stub and engagement["stub_start"] <= day <= engagement["stub_end"]:
        return stub
    label = cal.label_on(day)
    return label if label in engagement["periods"].split(",") else None


def rupees(value: Any) -> str:
    """An amount for display: ₹1,250.50 or -₹1,250.50, or MISSING when there is none."""
    if value is None:
        return MISSING
    amount = Decimal(str(value))
    return f"{'-' if amount < 0 else ''}₹{abs(amount):,}"


@contextmanager
def company_database(
    run: Run, company: str, *, write: bool = False, create: bool = False
) -> Iterator[duckdb.DuckDBPyConnection]:
    """The company's database (it must exist: the company has documents loaded, unless `create`,
    which makes it: a company may start with a diligence source file). With `write=True` it is
    backed up first (`backups/<run_id>/companies/<company>.duckdb`); each diligence command opens
    it for writing once."""
    path = company_db_path(run.root, company)
    if not path.is_file() and not create:
        raise DependencyMissing(
            f"no database for company {company!r}; ingest its documents first (`fin ingest`)"
        )
    ensure_database(path, "company")
    if write:
        backup(run.root, path, run)
    with connect(path, write=write) as con:
        yield con


def record_event(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, kind: str, item_id: int
) -> None:
    """Append the item, as it is now, to the audit table `diligence_events`."""
    table, column = KINDS[kind]
    [row] = fetch_dicts(con, f"SELECT * FROM {table} WHERE {column} = ?", [item_id])
    run.record(
        "diligence_events",
        {
            "company": company,
            "engagement_id": row["engagement_id"],
            "kind": kind,
            "item_id": str(item_id),
            "status": row["status"],
            "detail": json.dumps(row, default=str),
        },
    )


def open_engagement_row(con: duckdb.DuckDBPyConnection) -> dict[str, Any] | None:
    rows = fetch_dicts(con, "SELECT * FROM engagement WHERE status = 'open'")
    return rows[0] if rows else None


def is_open(run: Run, company: str) -> bool:
    """Whether the company has an open engagement (the list commands say so instead of E803)."""
    with company_database(run, company) as con:
        return open_engagement_row(con) is not None


def require_open(con: duckdb.DuckDBPyConnection, company: str) -> dict[str, Any]:
    """The open engagement. E803 when there is none."""
    row = open_engagement_row(con)
    if row is None:
        raise EngagementState(wording.no_open_engagement(company, loaded_years(con)))
    return row


def loaded_years(con: duckdb.DuckDBPyConnection) -> list[str]:
    """The fiscal years of the company's loaded statements: the periods E803 suggests."""
    rows = con.execute(
        "SELECT DISTINCT fiscal_year FROM documents WHERE status <> 'superseded' "
        "ORDER BY fiscal_year"
    ).fetchall()
    return [year for (year,) in rows]


def refuse_if_closed(con: duckdb.DuckDBPyConnection, company: str) -> None:
    """E803 when the company has engagements and none is open: the latest one is closed, so the
    classifications its gates signed off (ledger mappings, net debt and tax classes) stay as they
    were. A company with no engagement at all decides them freely."""
    row = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE status = 'open') FROM engagement"
    ).fetchone()
    if row is not None and row[0] and not row[1]:
        raise EngagementState(wording.engagement_closed(company))


MAX_DUE_DAYS = 3650


def check_due_days(company: str, days: int) -> int:
    """The credit terms in days. E846 unless whole days from 0 to MAX_DUE_DAYS."""
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= MAX_DUE_DAYS:
        raise CreditTermsInvalid(
            f"{company}: credit terms of {days!r} days; give whole days from 0 to {MAX_DUE_DAYS}. "
            "Nothing changed"
        ).with_context(due_days=days)
    return days


def open_engagement(
    run: Run,
    company: str,
    periods: list[str],
    threshold: Decimal | None,
    stub: str | None = None,
    due_days: int | None = None,
) -> dict[str, Any]:
    """Open an engagement for the periods (and the stub, e.g. 'FY27-YTD-SEP'), with the threshold
    and the credit terms in days (`due_days`) given or config.toml's. E803 when one is already
    open; E808 for a period that is no year of the company's calendar (`years_in`) or a stub
    `parse_stub` refuses; E846 for credit terms out of range."""
    config = load_config(run.root)
    if threshold is None:
        threshold = config.query_threshold
    due = config.invoice_due_days if due_days is None else check_due_days(company, due_days)
    try:
        cal = calendar_for(run.root, company, config.fiscal_year_start_month)
        periods = years_in(periods, cal)
        ytd = parse_stub(stub, periods, cal) if stub else None
    except ValueError as exc:
        raise SourcePeriodInvalid(f"{company}: {exc}; nothing opened") from exc
    with company_database(run, company, write=True, create=True) as con, transaction(con):
        existing = open_engagement_row(con)
        if existing is not None:
            raise EngagementState(
                wording.engagement_already_open(
                    company, existing["engagement_id"], existing["periods"]
                )
            )
        now = utcnow()
        new = con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, "
            "match_window_days, fx_window_days, invoice_due_days, status, "
            "opened_run_id, opened_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?) "
            "RETURNING engagement_id",
            [
                ",".join(periods),
                threshold,
                ytd and ytd.name,
                ytd and ytd.start,
                ytd and ytd.end,
                config.match_window_days,
                config.fx_window_days,
                due,
                run.run_id,
                now,
            ],
        ).fetchone()
        assert new is not None
        record_event(run, company, con, "engagement", new[0])
        return require_open(con, company)


def set_due_days(run: Run, company: str, days: int) -> dict[str, Any]:
    """Set the open engagement's credit terms (an unmatched invoice is overdue after `days`).
    Returns the engagement row and `before`, the earlier value. A bank_vs_invoices run made with
    other terms no longer matches its inputs, so gate G2 reopens until it runs again. E803 when no
    engagement is open; E846 for days out of range."""
    check_due_days(company, days)
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        engagement_id = engagement["engagement_id"]
        con.execute(
            "UPDATE engagement SET invoice_due_days = ? WHERE engagement_id = ?",
            [days, engagement_id],
        )
        record_event(run, company, con, "engagement", engagement_id)
        [row] = fetch_dicts(
            con, "SELECT * FROM engagement WHERE engagement_id = ?", [engagement_id]
        )
    return {"engagement": row, "before": engagement["invoice_due_days"]}


def format_due_days(company: str, result: dict[str, Any]) -> str:
    row, before = result["engagement"], result["before"]
    if before == row["invoice_due_days"]:
        return f"{company}: credit terms already {before} days; nothing changed"
    said = (
        f"{company}: credit terms {before} -> {row['invoice_due_days']} days for engagement "
        f"#{row['engagement_id']}"
    )
    return wording.credit_terms_changed(said, company)


def close_engagement(run: Run, company: str) -> dict[str, Any]:
    """Close the open engagement. E803 when there is none; E801 unless gate G3, the last of the
    client's review stops (ingestion, reconciliation, recasting), and every gate before it is
    approved. An engagement with no queries and no adjustments closes without its gates: there is
    nothing to lose (one opened for periods without data could never close). Open items
    (fin.diligence.open_items) never stop it."""
    from fin.diligence import gates

    with company_database(run, company, write=True) as con, transaction(con):
        engagement_id = require_open(con, company)["engagement_id"]
        work = con.execute(
            "SELECT (SELECT count(*) FROM accountant_queries WHERE engagement_id = ?) "
            "+ (SELECT count(*) FROM adjustments WHERE engagement_id = ?)",
            [engagement_id, engagement_id],
        ).fetchone()
        assert work is not None
        if work[0]:
            gates.require(gates.context(con, run.root, company), "G3", "fin engagement close")
        con.execute(
            "UPDATE engagement SET status = 'closed', closed_run_id = ?, closed_at = ? "
            "WHERE engagement_id = ?",
            [run.run_id, utcnow(), engagement_id],
        )
        record_event(run, company, con, "engagement", engagement_id)
        [row] = fetch_dicts(
            con, "SELECT * FROM engagement WHERE engagement_id = ?", [engagement_id]
        )
        return row


def engagement_status(run: Run, company: str) -> dict[str, Any]:
    """The open engagement, its queries counted by status and its adjustments counted and summed by
    status, its open items (fin.diligence.open_items) and the gates-off line when the data folder's
    gates are off. E803 when there is none."""
    from fin.diligence.gates import off_note

    with company_database(run, company) as con:
        engagement = require_open(con, company)
        engagement_id = engagement["engagement_id"]
        waiting = open_items.items(con, company, engagement_id)
        queries = dict(
            con.execute(
                "SELECT status, count(*) FROM accountant_queries WHERE engagement_id = ? "
                "GROUP BY status",
                [engagement_id],
            ).fetchall()
        )
        adjustments = {
            status: (count, total)
            for status, count, total in con.execute(
                "SELECT status, count(*), sum(amount) FROM adjustments WHERE engagement_id = ? "
                "GROUP BY status",
                [engagement_id],
            ).fetchall()
        }
    zero = (0, Decimal("0.00"))
    return {
        "company": company,
        "engagement": engagement,
        "queries": {status: queries.get(status, 0) for status in QUERY_STATUSES},
        "adjustments": {
            status: {
                "count": adjustments.get(status, zero)[0],
                "amount": adjustments.get(status, zero)[1],
            }
            for status in ADJUSTMENT_STATUSES
        },
        "open_items": waiting,
        "gates_off": off_note(run.root),
    }


def format_engagement(row: dict[str, Any]) -> str:
    line = (
        f"engagement #{row['engagement_id']} {row['status']}: periods {row['periods']}"
        + (f", stub {row['stub']} ({UNAUDITED})" if row.get("stub") else "")
        + f", query threshold {rupees(row['query_threshold'])}"
        + f", credit terms {row['invoice_due_days']} days"
        + f", opened {row['opened_at']:%Y-%m-%d}"
    )
    if row["closed_at"] is not None:
        line += f", closed {row['closed_at']:%Y-%m-%d}"
    return line


def format_status(result: dict[str, Any]) -> str:
    queries = ", ".join(f"{status} {n}" for status, n in result["queries"].items())
    adjustments = ", ".join(
        f"{status} {item['count']} ({rupees(item['amount'])})"
        for status, item in result["adjustments"].items()
    )
    return (
        f"{result['company']}: {format_engagement(result['engagement'])}\n"
        f"  queries: {queries}\n"
        f"  adjustments: {adjustments}\n" + "\n".join(open_items.format_items(result["open_items"]))
    ) + (f"\n  {result['gates_off']}" if result.get("gates_off") else "")

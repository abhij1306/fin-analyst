"""What the D4 reconciliations share (docs/product.md D4): a line, the books side, saving a run.

Each reconciliation is a function `compute(con, engagement, period) -> Computed`: deterministic SQL
and grouping over the loaded source rows, nothing written. `store.save` writes the run and its
lines; gate G2 (`fin.reconcile.checks`) computes again to tell whether the data changed since.
A line is a dict with the columns of `recon_items` but recon_id, item_no, item_id, needs_query
and query_id. Differences are queried, never fixed: nothing here changes company data.
"""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.db.conn import remembered
from fin.extract.profile_fields import GST_RETURNS

ZERO = Decimal("0.00")
QUERIED_KINDS = ("difference", "left_only", "right_only", "undated", "fx")
DETAIL_LEVELS = (
    "invoice",
    "ledger",
    "payroll",
    "match",
    "receipt",
    "balance",
    "order",
    "gst",
    "related_party",
    "check",
    "bank",
    "reported",
    "total",
)
SHOWN_ROWS = 5
NOT_TESTED = "not tested"
"""The key of the coverage line of a run that could test none of its lines (the cut-off tests)."""


@dataclass(frozen=True)
class Computed:
    lines: list[dict[str, Any]]
    left_file_id: int | None
    right_file_id: int | None
    unmapped: int = 0
    as_of: date | None = None
    due_days: int | None = None


def kind_of(left: Decimal | None, right: Decimal | None) -> str:
    """matched only when both sides are there and equal: a zero on one side only is left_only or
    right_only, and no side at all is not_reconciled."""
    if left is None or right is None:
        return {(True, False): "left_only", (False, True): "right_only"}.get(
            (left is not None, right is not None), "not_reconciled"
        )
    return "matched" if left == right else "difference"


def difference_of(kind: str, left: Decimal | None, right: Decimal | None) -> Decimal | None:
    """left - right, a missing side counting as 0 for a left_only or right_only line (the amount
    that is only on one side). None when the line compares nothing: not_reconciled, or both sides
    missing (missing is not zero)."""
    if kind == "not_reconciled" or (left is None and right is None):
        return None
    return (left or ZERO) - (right or ZERO)


def make_line(
    level: str,
    key: str,
    left: Decimal | None,
    right: Decimal | None,
    left_source: str | None,
    right_source: str | None,
    *,
    kind: str | None = None,
    account: str | None = None,
    ledger: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """A reconciliation line; its difference is `difference_of` its kind and sides."""
    kind = kind or kind_of(left, right)
    return {
        "kind": kind,
        "level": level,
        "key": key,
        "note": note,
        "account": account,
        "ledger": ledger,
        "left_amount": left,
        "right_amount": right,
        "difference": difference_of(kind, left, right),
        "left_source": left_source,
        "right_source": right_source,
    }


def needs_query(line: dict[str, Any], threshold: Decimal) -> bool:
    """A line of `QUERIED_KINDS` at a detail level at or above the threshold (a line with no
    difference never)."""
    return (
        line["level"] in DETAIL_LEVELS
        and line["kind"] in QUERIED_KINDS
        and line["difference"] is not None
        and abs(line["difference"]) >= threshold
    )


def largest(lines: list[dict[str, Any]], shown: int | None) -> list[dict[str, Any]]:
    """The `shown` lines to look at first: those that need a query and have none, then the largest
    in rupees (one with no rupee value first); every line, as ordered, when they are no more."""
    if shown is None or len(lines) <= shown:
        return lines

    def weight(line: dict[str, Any]) -> tuple[bool, Decimal]:
        value = line.get("amount_inr")
        value = line["difference"] if value is None else value
        waiting = line["needs_query"] and not line["query_id"]
        return waiting, Decimal("Infinity") if value is None else abs(value)

    return sorted(lines, key=weight, reverse=True)[:shown]


def printed(
    lines: list[dict[str, Any]], text: Callable[[dict[str, Any]], str], shown: int | None
) -> list[str]:
    """The text of the `largest` lines, then how many are left out."""
    chosen = largest(lines, shown)
    if len(chosen) == len(lines):
        return [text(line) for line in lines]
    waiting = sum(1 for line in lines if line["needs_query"] and not line["query_id"])
    note = f"  the first {len(chosen)} of {len(lines)} lines, {waiting} of them need a query"
    return [*map(text, chosen), note]


def rows_text(refs: list[tuple[str, str, int]]) -> str | None:
    """'file sheet!2, 3 and 4 more' for (file name, sheet, row) references, per file and sheet."""
    groups: dict[tuple[str, str], list[int]] = {}
    for file_name, sheet, row in refs:
        groups.setdefault((file_name, sheet), []).append(row)
    parts = []
    for (file_name, sheet), rows in groups.items():
        more = f" and {len(rows) - SHOWN_ROWS} more" if len(rows) > SHOWN_ROWS else ""
        shown = ", ".join(str(row) for row in rows[:SHOWN_ROWS])
        parts.append(f"{file_name} {sheet}!{shown}{more}")
    return "; ".join(parts) or None


def count_text(counts: Mapping[tuple[str, str], int]) -> str | None:
    """'file sheet (1230 lines); other file sheet (17 lines)' for the lines counted per (file name,
    sheet): every file and sheet they came from."""
    return "; ".join(f"{file} {sheet} ({n} lines)" for (file, sheet), n in counts.items()) or None


def month_of(day: date) -> str:
    return f"{day.year}-{day.month:02d}"


def input_hash(computed: Computed, threshold: Decimal) -> str:
    """sha256 of what a reconciliation compared: its lines, files, the threshold and the credit
    terms it aged invoices with (bank_vs_invoices), so a change to any of them makes a run stale."""
    value = [
        computed.lines,
        computed.left_file_id,
        computed.right_file_id,
        str(threshold),
        computed.due_days,
    ]
    text = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


SAME_PERIOD = (
    "SELECT s.file_id FROM source_files s JOIN source_files f ON f.file_id = ? AND s.kind = f.kind "
    "AND s.period = f.period AND s.engagement_id = f.engagement_id WHERE s.status = 'loaded'"
)


def loaded_file(
    con: duckdb.DuckDBPyConnection, engagement_id: int, kind: str, period: str
) -> tuple[int, str, date, date] | None:
    """(file_id, file_name, period_start, period_end) of the period's loaded file of that kind (of
    a GST return's months, the last file and the dates they cover together; `SAME_PERIOD` gives
    every file): the engagement's loaded files are read once per state of the database
    (`remembered`)."""
    return remembered(
        con, ("loaded files", engagement_id), lambda: _loaded(con, engagement_id)
    ).get((kind, period))


def _loaded(
    con: duckdb.DuckDBPyConnection, engagement_id: int
) -> dict[tuple[str, str], tuple[int, str, date, date]]:
    rows = con.execute(
        "SELECT kind, period, file_id, file_name, min(period_start) OVER same, "
        "max(period_end) OVER same FROM source_files "
        "WHERE engagement_id = ? AND status = 'loaded' AND period IS NOT NULL "
        "WINDOW same AS (PARTITION BY kind, period) "
        "QUALIFY row_number() OVER (PARTITION BY kind, period ORDER BY file_id DESC) = 1",
        [engagement_id],
    ).fetchall()
    return {(row[0], row[1]): (row[2], row[3], row[4], row[5]) for row in rows}


def require_file(
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement_id: int,
    kind: str,
    period: str,
    what: str,
) -> tuple[int, str, date, date]:
    found = loaded_file(con, engagement_id, kind, period)
    if found is None:
        how = f"`fin ingest {company} <file> --kind {kind}`"
        if kind in GST_RETURNS:
            how = (
                f"`fin profile propose {company} <file>` when no profile reads it, then "
                f"`fin ingest {company} <file> --kind gst --profile <name>`"
            )
        raise ReconCannotRun(f"{company} {period}: no loaded {what} ({how}); nothing recorded")
    return found


def confirmed_ledgers(con: duckdb.DuckDBPyConnection, accounts: tuple[str, ...]) -> list[str]:
    """The ledgers the user confirmed to one of the accounts."""
    marks = ", ".join("?" for _ in accounts)
    return [
        ledger
        for (ledger,) in con.execute(
            f"SELECT ledger FROM ledger_accounts WHERE status = 'confirmed' "
            f"AND account IN ({marks}) ORDER BY ledger",
            list(accounts),
        ).fetchall()
    ]


def unconfirmed_blocks(con: duckdb.DuckDBPyConnection, voucher_file_id: int) -> int:
    """Ledgers of the Ledger Vouchers not confirmed to an account (their side may be incomplete),
    counted for every file once per state of the database (`remembered`)."""
    return remembered(con, ("unconfirmed blocks",), lambda: _unconfirmed(con)).get(
        voucher_file_id, 0
    )


def _unconfirmed(con: duckdb.DuckDBPyConnection) -> dict[int, int]:
    rows = con.execute(
        "SELECT file_id, count(DISTINCT ledger) FROM ledger_blocks WHERE ledger NOT IN "
        "(SELECT ledger FROM ledger_accounts WHERE status = 'confirmed') GROUP BY file_id"
    ).fetchall()
    return {int(row[0]): int(row[1]) for row in rows}


def no_ledger(company: str, period: str, accounts: tuple[str, ...], what: str) -> ReconCannotRun:
    """E840: no ledger is confirmed to the accounts."""
    return ReconCannotRun(
        f"{company} {period}: no ledger is confirmed to {what} ({', '.join(accounts)}); map "
        f"the ledgers first (`fin map ledgers {company}`, then the user confirms); nothing "
        "recorded"
    )


def books_entries(
    con: duckdb.DuckDBPyConnection,
    company: str,
    period: str,
    voucher_file_id: int,
    accounts: tuple[str, ...],
    what: str,
) -> list[Any]:
    """The Ledger Vouchers entries (sheet, row, date, particulars, voucher no, debit, credit,
    voucher type, ledger) of the ledgers confirmed to the accounts. E840 when no ledger is."""
    ledgers = confirmed_ledgers(con, accounts)
    if not ledgers:
        raise no_ledger(company, period, accounts, what)
    marks = ", ".join("?" for _ in ledgers)
    return con.execute(
        f'SELECT sheet, "row", entry_date, particulars, voucher_no, debit, credit, '
        "voucher_type, ledger "
        f'FROM ledger_entries WHERE file_id = ? AND ledger IN ({marks}) ORDER BY sheet, "row"',
        [voucher_file_id, *ledgers],
    ).fetchall()

"""Data-pack hygiene checks (SPEC-22 item 8, docs/product.md D3): what a loaded source file shows
about the data pack itself. Each is a finding, never a repair: the rows stay as filed.

- `register_date_swap` (registers): an invoice dated outside every period of the engagement whose
  day is 12 or less and differs from its month, where the date with day and month swapped falls in
  a period of the engagement, in a month the register does not run into: one with, or right after
  one with, an invoice after the 12th (a day that cannot be a month) is real. A date column that is
  swapped as a whole is `fin.extract.date_swap`'s.
- `books_cut_short` (Ledger Vouchers): the last voucher is more than `books_end_days` (rule,
  `fin playbook rules`) before the period end, or the file has no voucher; the finding names the
  period's trial balance, whose closing balances then stand at an earlier date than the header.
- `tb_unbalanced` (trial balance): its ledgers' debits and credits do not net to zero, or no
  ledger is a profit and loss ledger (under a Tally P&L primary group, or confirmed to a profit and
  loss account).
"""

from datetime import date
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin.diligence.engagement import period_on
from fin.diligence.registers import Line
from fin.diligence.tally import Entry, TbRow, ancestors
from fin.extract.profiles import norm
from fin.periods import Calendar, shift
from fin.playbook.resolve import resolve
from fin.playbook.store import load

DATE_SWAP = "register_date_swap"
CUT_SHORT = "books_cut_short"
UNBALANCED = "tb_unbalanced"
PL_GROUPS = frozenset(
    norm(g)
    for g in (
        "Sales Accounts",
        "Purchase Accounts",
        "Direct Incomes",
        "Direct Expenses",
        "Indirect Incomes",
        "Indirect Expenses",
    )
)


def date_swaps(
    lines: list[Line], file_name: str, engagement: dict[str, Any], cal: Calendar
) -> list[dict[str, Any]]:
    """A finding per invoice line whose date is outside the engagement but in it with day and month
    swapped, in a month the register does not run into (the module docstring)."""
    billed = {shift(x.invoice_date, n) for x in lines if x.invoice_date.day > 12 for n in (0, 1)}
    out = []
    for line in lines:
        day = line.invoice_date
        if day.day > 12 or day.day == day.month or period_on(day, engagement, cal):
            continue
        if day.replace(day=1) in billed:
            continue
        swapped = date(day.year, day.day, day.month)
        period = period_on(swapped, engagement, cal)
        if period is None:
            continue
        where = f"{line.sheet}!{line.row}"
        out.append(
            {
                "file_name": file_name,
                "check_name": DATE_SWAP,
                "finding": "day_month_swapped",
                "statement": f"{line.kind}_register",
                "period": period,
                "label": f"{line.values['invoice_no']} ({where})",
                "fin_value": line.amount_inr,
                "fin_printed": day.isoformat(),
                "other_printed": swapped.isoformat(),
                "fin_source": where,
                "message": (
                    f"{line.kind} register {where}: invoice date {day.isoformat()} is outside the "
                    f"engagement; read day-first it would be {swapped.isoformat()} ({period}). "
                    "Row kept as filed"
                ),
            }
        )
    return out


def date_swap_line(found: list[dict[str, Any]], company: str) -> list[str]:
    if not found:
        return []
    return [
        f"{len(found)} invoice dates fall in the engagement only with day and month swapped (rows "
        f"kept as filed; findings, not failures): `fin findings list {company}`"
    ]


def books_end_rule(root: Any, company: str, engagement_id: int) -> tuple[int, str]:
    """(books_end_days, where the value came from) for the company's open engagement."""
    found = resolve(load(root).entries, "books_end_days", company, engagement_id)
    return cast(int, found.value), found.source


def cut_short(
    entries: list[Entry], file: dict[str, Any], tb_file: str | None, rule: tuple[int, str]
) -> list[dict[str, Any]]:
    """The `books_cut_short` finding of a Ledger Vouchers file, or none."""
    days, source = rule
    end: date = file["period_end"]
    last = max((e.date for e in entries), default=None)
    if last is not None and (end - last).days <= days:
        return []
    shown = last.isoformat() if last is not None else "no voucher"
    gap = f"{(end - last).days} days before" if last is not None else "no voucher up to"
    return [
        {
            "file_name": file["file_name"],
            "check_name": CUT_SHORT,
            "finding": "last_voucher_early",
            "statement": "ledger_vouchers",
            "period": file["period"],
            "label": "last voucher",
            "fin_printed": shown,
            "other_printed": end.isoformat(),
            "other_file": tb_file,
            "message": (
                f"Ledger Vouchers {file['period']}: last voucher {shown}, {gap} the period end "
                f"{end.isoformat()} (books_end_days {days}, {source}); the {file['period']} trial "
                f"balance{f' {tb_file}' if tb_file else ''} may stand at an earlier date. Rows "
                "kept as filed"
            ),
        }
    ]


def tb_file_name(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> str | None:
    row = con.execute(
        "SELECT file_name FROM source_files WHERE kind = 'trial_balance' AND status = 'loaded' "
        "AND engagement_id = ? AND period = ?",
        [engagement_id, period],
    ).fetchone()
    return None if row is None else str(row[0])


def _pl_ledgers(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {
        ledger
        for (ledger,) in con.execute(
            "SELECT ledger FROM ledger_accounts WHERE status = 'confirmed' "
            "AND statement = 'profit_and_loss'"
        ).fetchall()
    }


def unbalanced(
    con: duckdb.DuckDBPyConnection, rows: list[TbRow], names: list[str], file: dict[str, Any]
) -> list[dict[str, Any]]:
    """The `tb_unbalanced` findings of a trial balance: debits not netting to credits, and no
    profit and loss ledger."""
    ledgers = [i for i, r in enumerate(rows) if r.row_type == "ledger"]
    debit = sum((rows[i].debit for i in ledgers), Decimal("0.00"))
    credit = sum((rows[i].credit for i in ledgers), Decimal("0.00"))
    base = {
        "file_name": file["file_name"],
        "check_name": UNBALANCED,
        "statement": "trial_balance",
        "period": file["period"],
    }
    out = []
    if debit != credit:
        out.append(
            base
            | {
                "finding": "debits_credits_differ",
                "label": "ledger debits and credits",
                "fin_value": debit,
                "other_value": credit,
                "difference": debit - credit,
                "message": (
                    f"trial balance {file['period']}: its ledgers' closing debits and credits do "
                    "not net to zero; rows kept as filed"
                ),
            }
        )
    confirmed = _pl_ledgers(con)
    if not any(
        names[i] in confirmed
        or {norm(rows[i].filed_group), norm(rows[i].filed_parent)} & PL_GROUPS
        or any(norm(names[g]) in PL_GROUPS for g in ancestors(rows, i))
        for i in ledgers
    ):
        out.append(
            base
            | {
                "finding": "no_profit_and_loss_ledgers",
                "label": "profit and loss ledgers",
                "message": (
                    f"trial balance {file['period']}: no ledger sits under a profit and loss "
                    "group (Sales, Purchase, Direct or Indirect Incomes and Expenses) or is "
                    "confirmed to a profit and loss account; it may be a balance sheet only "
                    "export. Rows kept as filed"
                ),
            }
        )
    return out

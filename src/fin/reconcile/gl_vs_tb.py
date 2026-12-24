"""gl_vs_tb (docs/product.md D4): Ledger Vouchers movements vs the trial balance, per ledger.

Left is the Ledger Vouchers' movement of the ledger in the period (debit - credit), right is what
the trial balance says it must be, difference = movement - trial balance:

- when the trial balance files opening balances: closing less opening, for every ledger. An opening
  that is not the prior trial balance's closing is one roll-up line, listed;
- when it files none, a profit and loss ledger: its closing (the year's amounts; Tally starts them
  at zero; the stub's trial balance is year to date, so the same); a balance sheet ledger: its
  closing less the closing in the prior period's trial balance (the previous annual period; the
  last annual period for the stub), else less the opening the Ledger Vouchers print for it. With
  none of these it is listed as not_reconciled (an opening inferred from the movements would make
  the check circular). Tally closes the year's profit into the Profit & Loss A/c at year end
  without a voucher, so there the ledgers confirmed to other equity are compared together, with the
  prior period's profit and loss ledgers' net added to their movement (the note shows it); without a
  prior trial balance that net is not known, and the line is not_reconciled.

A ledger not confirmed to an account is listed as unmapped (not compared: fin cannot tell its
side). A ledger in the Ledger Vouchers but not the trial balance is left_only; one in the trial
balance with no ledger block is right_only. A line at or above the threshold needs a query.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import duckdb

from fin.diligence.engagement import rupees
from fin.reconcile.base import (
    SHOWN_ROWS,
    ZERO,
    Computed,
    loaded_file,
    make_line,
    require_file,
    rows_text,
    unconfirmed_blocks,
)

NAME = "gl_vs_tb"
RETAINED = "other_equity"
NO_OPENING = (
    "balance sheet ledger with no opening balance: the trial balance files none, and there is no "
    "prior trial balance or printed opening to start from"
)
NO_PROFIT = (
    "no prior trial balance: the prior period's profit, which Tally closes into these ledgers at "
    "year end without a voucher, is not known"
)
UNREAD = "its opening balance in the trial balance could not be read"


@dataclass
class Side:
    amount: Decimal = ZERO
    refs: list[tuple[str, str, int]] = field(default_factory=list)
    present: bool = False


def _tb(con: duckdb.DuckDBPyConnection, file_id: int, file_name: str) -> dict[str, Side]:
    out: dict[str, Side] = {}
    for sheet, row, ledger, net in con.execute(
        'SELECT sheet, "row", ledger, closing_debit - closing_credit FROM trial_balance '
        "WHERE file_id = ? AND row_type = 'ledger' ORDER BY sheet, \"row\"",
        [file_id],
    ).fetchall():
        side = out.setdefault(ledger, Side(present=True))
        side.amount += net
        side.refs.append((file_name, sheet, row))
    return out


def _movements(con: duckdb.DuckDBPyConnection, file_id: int, file_name: str) -> dict[str, Side]:
    out: dict[str, Side] = {}
    for sheet, row, ledger in con.execute(
        'SELECT sheet, "row", ledger FROM ledger_blocks WHERE file_id = ? ORDER BY sheet, "row"',
        [file_id],
    ).fetchall():
        side = out.setdefault(ledger, Side(present=True))
        if not side.refs:
            side.refs.append((file_name, sheet, row))
    entered: set[str] = set()
    for sheet, row, ledger, net in con.execute(
        'SELECT sheet, "row", ledger, debit - credit FROM ledger_entries WHERE file_id = ? '
        'ORDER BY sheet, "row"',
        [file_id],
    ).fetchall():
        side = out.setdefault(ledger, Side(present=True))
        if ledger not in entered:
            side.refs = []
            entered.add(ledger)
        side.amount += net
        side.refs.append((file_name, sheet, row))
    return out


def _prior_period(engagement: dict[str, Any], period: str) -> str | None:
    annual = engagement["periods"].split(",")
    if period == engagement.get("stub"):
        return annual[-1]
    index = annual.index(period)
    return annual[index - 1] if index else None


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    eid = engagement["engagement_id"]
    return (
        loaded_file(con, eid, "trial_balance", period) is not None
        and loaded_file(con, eid, "ledger_vouchers", period) is not None
    )


def _prior_tb(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str
) -> dict[str, Side] | None:
    """The prior period's trial balance, None when there is none loaded."""
    prior_name = _prior_period(engagement, period)
    if not prior_name:
        return None
    prior_file = loaded_file(con, engagement["engagement_id"], "trial_balance", prior_name)
    return _tb(con, prior_file[0], prior_file[1]) if prior_file else None


def _openings(
    con: duckdb.DuckDBPyConnection, file_id: int, file_name: str
) -> dict[str, Side] | None:
    """The opening balances the Ledger Vouchers print, None when they print none. A ledger printed
    in several blocks (a sheet per month) has no one opening for the period and is left out."""
    rows = con.execute(
        'SELECT any_value(sheet), any_value("row"), ledger, any_value(opening) FROM ledger_blocks '
        "WHERE file_id = ? GROUP BY ledger HAVING count(*) = 1 AND count(opening) = 1 "
        "ORDER BY ledger",
        [file_id],
    ).fetchall()
    return {
        ledger: Side(opening, [(file_name, sheet, row)], present=True)
        for sheet, row, ledger, opening in rows
    } or None


def _filed_openings(con: duckdb.DuckDBPyConnection, file_id: int) -> dict[str, Side] | None:
    """The opening balances the trial balance files (their row is the closing's), None when it
    files none; a ledger with one that could not be read is not among them."""
    rows = con.execute(
        "SELECT ledger, sum(opening_debit - opening_credit) FROM trial_balance WHERE file_id = ? "
        "AND row_type = 'ledger' GROUP BY ledger HAVING count(*) = count(opening_debit) "
        "ORDER BY ledger",
        [file_id],
    ).fetchall()
    return {ledger: Side(net, present=True) for ledger, net in rows} or None


def _reopened(
    filed: dict[str, Side],
    prior: dict[str, Side] | None,
    mapping: dict[str, tuple[Any, Any]],
) -> list[dict[str, Any]]:
    """One roll-up line when balance sheet ledgers open at another figure than they closed at in the
    prior trial balance (but other equity, which takes the year's profit)."""
    moved = {
        ledger: (side.amount, prior[ledger].amount)
        for ledger, side in filed.items()
        if prior and ledger in prior and side.amount != prior[ledger].amount
        and mapping.get(ledger, ("", ""))[1] == "balance_sheet" and mapping[ledger][0] != RETAINED
    }  # fmt: skip
    if not moved:
        return []
    largest = sorted(moved, key=lambda x: -abs(moved[x][0] - moved[x][1]))[:SHOWN_ROWS]
    named = ", ".join(f"{x} {rupees(moved[x][0] - moved[x][1])}" for x in largest)
    left, right = (sum((v[at] for v in moved.values()), ZERO) for at in (0, 1))
    note = f"{len(moved)} ledgers open at another figure than the prior trial balance's: {named}"
    key = "opening against the prior closing"
    return [make_line("coverage", key, left, right, None, None, kind="difference", note=note)]


def _confirmed(con: duckdb.DuckDBPyConnection) -> dict[str, tuple[Any, Any]]:
    """ledger -> (account, statement) of the confirmed ledger mappings."""
    rows = con.execute(
        "SELECT ledger, account, statement FROM ledger_accounts WHERE status = 'confirmed'"
    ).fetchall()
    return {ledger: (account, statement) for ledger, account, statement in rows}


def gl_vs_tb(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """Ledger Vouchers movements vs the trial balance for the period. E840 without its trial
    balance or Ledger Vouchers."""
    eid = engagement["engagement_id"]
    tb = require_file(con, company, eid, "trial_balance", period, "trial balance")
    lv = require_file(con, company, eid, "ledger_vouchers", period, "Ledger Vouchers")
    closing, moved = _tb(con, tb[0], tb[1]), _movements(con, lv[0], lv[1])
    prior, filed = _prior_tb(con, engagement, period), _filed_openings(con, tb[0])
    printed = prior is None and filed is None
    before = filed or prior or _openings(con, lv[0], lv[1])
    mapping = _confirmed(con)
    lines = _reopened(filed, prior, mapping) if filed else []
    retained: list[str] = []
    ledgers: set[str] = {*closing, *moved, *(before or {})}
    for ledger in sorted(ledgers):
        account, statement = mapping.get(ledger, (None, None))
        if ledger not in closing and ledger not in moved and statement != "balance_sheet":
            continue
        if statement is None:
            lines.append(
                make_line(
                    "ledger", ledger, None, None, None, None, kind="unmapped",
                    note="not confirmed to an account: fin cannot tell its side, so it is not "
                    "compared",
                )
            )  # fmt: skip
            continue
        if account == RETAINED and statement == "balance_sheet" and not filed:
            retained.append(ledger)
            continue
        if filed and ledger in closing and ledger not in filed:
            lines.append(_not_reconciled(ledger, account, moved.get(ledger), UNREAD))
            continue
        unknown = before is None or (printed and ledger not in before)
        if statement == "balance_sheet" and unknown:
            lines.append(_not_reconciled(ledger, account, moved.get(ledger), NO_OPENING))
            continue
        opened = before if filed or statement == "balance_sheet" else None
        lines.append(_line(ledger, account, moved.get(ledger), closing.get(ledger), opened))
    if retained:
        lines.append(_retained(retained, moved, closing, None if printed else before, mapping))
    return Computed(lines, lv[0], tb[0], unconfirmed_blocks(con, lv[0]))


def _not_reconciled(
    ledger: str, account: str | None, moved: Side | None, note: str
) -> dict[str, Any]:
    return make_line(
        "ledger", ledger, moved.amount if moved else None, None,
        rows_text(moved.refs) if moved else None, None, kind="not_reconciled", account=account,
        note=note,
    )  # fmt: skip


def _line(
    ledger: str,
    account: str | None,
    moved: Side | None,
    now: Side | None,
    opened: dict[str, Side] | None,
) -> dict[str, Any]:
    """The movement against closing less opening (`opened`, None for one that starts at nil)."""
    then = (opened or {}).get(ledger)
    sides = [side for side in (now, then) if side]
    expected = (now.amount if now else ZERO) - (then.amount if then else ZERO) if sides else None
    return make_line(
        "ledger", ledger, moved.amount if moved else None, expected,
        rows_text(moved.refs) if moved else None,
        rows_text([ref for side in sides for ref in side.refs]), account=account,
    )  # fmt: skip


def _retained(
    ledgers: list[str],
    moved: dict[str, Side],
    closing: dict[str, Side],
    before: dict[str, Side] | None,
    mapping: dict[str, tuple[Any, Any]],
) -> dict[str, Any]:
    """One line for the ledgers confirmed to other equity (the prior profit rolls into them)."""
    key = ", ".join(ledgers)
    movement = [moved[ledger] for ledger in ledgers if ledger in moved]
    refs_left = [ref for side in movement for ref in side.refs]
    if before is None:
        return make_line(
            "ledger", key, sum((s.amount for s in movement), ZERO) if movement else None, None,
            rows_text(refs_left), None, kind="not_reconciled", account=RETAINED,
            note=NO_PROFIT,
        )  # fmt: skip
    profit = sum(
        (
            side.amount
            for ledger, side in before.items()
            if mapping.get(ledger, ("", ""))[1] == "profit_and_loss"
        ),
        ZERO,
    )
    now = [closing[ledger] for ledger in ledgers if ledger in closing]
    then = [before[ledger] for ledger in ledgers if ledger in before]
    expected = sum((s.amount for s in now), ZERO) - sum((s.amount for s in then), ZERO)
    refs_right = [ref for side in [*now, *then] for ref in side.refs]
    return make_line(
        "ledger", key,
        (sum((s.amount for s in movement), ZERO) if movement else ZERO) + profit,
        expected if now or then else None,
        rows_text(refs_left), rows_text(refs_right), account=RETAINED,
        note=f"Ledger Vouchers movement plus {rupees(profit)}, the prior period's profit and "
        "loss ledgers' net (debit - credit) that Tally closes into these ledgers at year end",
    )  # fmt: skip

"""bank_vs_ledger: the bank statements' lines against the bank ledgers in the Ledger Vouchers
(docs/diligence.md, "Bank lines and the bank ledger"), gate G2's bank reconciliation.

Which ledger is an account's: the playbook rule `bank_ledgers` when it says so, else the only one
whose name ends with the account's number (or its last digits), else the ledger confirmed to a bank
or borrowings account that agrees with the most of the account's lines and with
at least half of them (or of its own entries, when fewer), else the only one left for the only
account left. An account with none of these is one line for the user: name its ledger, or query it.

A credit in the bank is a debit in the books. Lines and entries of one amount are paired in date
order, at most the rule `fx_window_days` apart (a cheque clears days after it is booked), over the
whole engagement, so an entry of one year may be in the bank in the next. What is left of a day is
paired when both sides add up to the same for the day (one bank debit for a payroll booked by
employee). Amounts are signed: money in is positive. Lines, per period:

- account: the account's net movement in the bank and in the books, with the ledger, how it was
  chosen and how many lines agree; a roll-up, listed;
- bank: a bank line not in the books (left_only), or an entry not in the bank (right_only);
- coverage, not_reconciled: entries on days no loaded statement covers, a bank ledger with no
  statement, and a foreign-currency account (its books are in rupees); listed.

Nothing here changes company data to make a line tie.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.db.conn import remembered
from fin.diligence.bank_mask import account_ledgers, account_masker
from fin.diligence.engagement import rupees
from fin.diligence.mask import Parties
from fin.playbook import values
from fin.reconcile.bank import BANK_ACCOUNTS
from fin.reconcile.bank_lines import BANK_LINES, period_bounds
from fin.reconcile.base import ZERO, Computed, kind_of, loaded_file, make_line

NAME = "bank_vs_ledger"
BORROWINGS = ("st_borrowings", "borrowings", "lt_borrowings")
ENTRIES = """
SELECT e.ledger, m.account, s.file_name || ' ' || e.sheet || '!' || e."row", e.entry_date,
    e.debit - e.credit, concat_ws(' ', e.particulars, e.voucher_type, e.voucher_no), s.file_id,
    e.particulars
FROM ledger_entries e JOIN source_files s USING (file_id)
JOIN ledger_accounts m ON m.ledger = e.ledger AND m.status = 'confirmed'
WHERE s.status = 'loaded' AND s.engagement_id = ? AND list_contains(?, m.account)
    AND e.debit <> e.credit
ORDER BY s.file_id, e.sheet, e."row"
"""


@dataclass
class Move:
    """A bank line or a ledger entry: money in is positive."""

    source: str
    day: date
    amount: Decimal
    text: str
    party: str | None
    file_id: int
    found: "Move | None" = None


@dataclass
class Account:
    name: str
    moves: list[Move] = field(default_factory=list)
    covered: set[tuple[date, date]] = field(default_factory=set)
    ledger: str | None = None
    chosen: str = ""

    def covers(self, day: date) -> bool:
        return any(a <= day <= b for a, b in self.covered)


@dataclass
class Data:
    accounts: list[Account]
    foreign: dict[str, list[date]]
    ledgers: dict[str, list[Move]]
    banks: set[str]
    window: int


def pair(bank: list[Move], books: list[Move], window: int) -> list[tuple[Move, Move]]:
    """The lines and entries of one amount paired in date order, at most `window` days apart; then
    those left of a day whose sides add up to the same (each paired with the other side's first)."""
    out: list[tuple[Move, Move]] = []
    entries: dict[Decimal, list[Move]] = defaultdict(list)
    for entry in sorted(books, key=lambda m: m.day):
        entries[entry.amount].append(entry)
    at: dict[Decimal, int] = defaultdict(int)
    for line in sorted(bank, key=lambda m: m.day):
        mine, n = entries.get(line.amount, []), at[line.amount]
        while n < len(mine) and (line.day - mine[n].day).days > window:
            n += 1
        if n < len(mine) and (mine[n].day - line.day).days <= window:
            out.append((line, mine[n]))
            n += 1
        at[line.amount] = n
    done = {id(m) for both in out for m in both}
    days: dict[tuple[date, bool], tuple[list[Move], list[Move]]] = defaultdict(lambda: ([], []))
    for side, moves in enumerate((bank, books)):
        for m in moves:
            if id(m) not in done:
                days[m.day, m.amount > 0][side].append(m)
    for lines, booked in days.values():
        if lines and sum(m.amount for m in lines) == sum(m.amount for m in booked):
            out += [(m, booked[0]) for m in lines] + [(lines[0], m) for m in booked[1:]]
    return out


def _load(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> Data:
    parties, eid = Parties(con), engagement["engagement_id"]
    names = dict(con.execute("SELECT file_id, file_name FROM source_files").fetchall())
    accounts: dict[str, Account] = {}
    foreign: dict[str, list[date]] = {}
    for row in con.execute(BANK_LINES, [eid]).fetchall():
        fid, sheet, number, day, currency, ref, remarks, credit, debit, name, start, end = row
        if currency != "INR":
            foreign.setdefault(name, []).append(day)
            continue
        account = accounts.setdefault(name, Account(name))
        account.covered.add((start, end))
        text = " ".join(x for x in (ref, remarks) if x)
        source = f"{names[fid]} {sheet}!{number}"
        if credit != debit:
            account.moves.append(
                Move(source, day, credit - debit, text, parties.find(text), fid)
            )  # fmt: skip
    ledgers: dict[str, list[Move]] = {}
    banks: set[str] = set()
    for ledger, mapped, source, day, amount, text, fid, other in con.execute(
        ENTRIES, [eid, [*BANK_ACCOUNTS, *BORROWINGS]]
    ).fetchall():
        move = Move(source, day, amount, text, parties.party(other), fid)
        ledgers.setdefault(ledger, []).append(move)
        if mapped in BANK_ACCOUNTS:
            banks.add(ledger)
    data = Data(
        list(accounts.values()), foreign, ledgers, banks, values.days(con, "fx_window_days")
    )
    _assign(con, data)
    for account in data.accounts:
        for line, entry in pair(account.moves, ledgers.get(account.ledger or "", []), data.window):
            line.found, entry.found = line.found or entry, entry.found or line
    return data


def stated(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    """The ledger of each account the rule `bank_ledgers` names."""
    value = values.read(con, "bank_ledgers").value
    return dict(item.split("=", 1) for item in cast(tuple[str, ...], value or ()))


def by_name(
    con: duckdb.DuckDBPyConnection, accounts: list[str], ledgers: set[str]
) -> dict[str, tuple[str, str]]:
    """account -> (its ledger, how it was chosen): the ledger the rule `bank_ledgers` states, else
    the only one whose name has the account's number (`bank_mask.account_ledgers`)."""
    said, mask, free = stated(con), account_masker(con), set(ledgers)
    source, out = values.read(con, "bank_ledgers").source, {}
    for account in accounts:
        named = [n for n in sorted(free) if said.get(account) in (n, mask(n))]
        if named:
            out[account] = (named[0], f"bank_ledgers, {source}")
            free.discard(named[0])
    numbered = account_ledgers(con, [a for a in accounts if a not in said], sorted(free))
    return out | {a: (ledger, "its name has the account number") for a, ledger in numbered.items()}


def chosen(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]
) -> dict[str, tuple[str, str]]:
    """account -> (its ledger, how it was chosen) as bank_vs_ledger pairs them."""
    return {a.name: (a.ledger, a.chosen) for a in _data(con, engagement).accounts if a.ledger}


def _assign(con: duckdb.DuckDBPyConnection, data: Data) -> None:
    """Give each account its ledger, each ledger once."""
    said, free = stated(con), set(data.ledgers)
    for name, (ledger, how) in by_name(con, [a.name for a in data.accounts], free).items():
        account = next(a for a in data.accounts if a.name == name)
        account.ledger, account.chosen = ledger, how
        free.discard(ledger)
    scores = []
    for account in data.accounts:
        if account.ledger or account.name in said:
            continue
        for ledger in free:
            booked = [m for m in data.ledgers[ledger] if account.covers(m.day)]
            count = len(pair(account.moves, booked, data.window))
            if count and count * 2 >= min(len(account.moves), len(booked)):
                scores.append((-count, account.name, ledger, account))
    for count, _, ledger, account in sorted(scores, key=lambda s: s[:3]):
        if account.ledger is None and ledger in free:
            account.ledger, account.chosen = ledger, f"{-count} lines agree"
            free.discard(ledger)
    left = [a for a in data.accounts if a.ledger is None and a.name not in said]
    if len(left) == 1 and len(free) == 1:
        left[0].ledger, left[0].chosen = free.pop(), "the only bank ledger left"


def _data(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> Data:
    key = ("bank and ledger", repr(sorted(engagement.items(), key=str)))
    return remembered(con, key, lambda: _load(con, engagement))


def _inside(con: Any, engagement: dict[str, Any], period: str) -> tuple[date, date]:
    return period_bounds(con, engagement)[period]


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    """The period has rupee bank lines and Ledger Vouchers with a bank ledger's entries."""
    return has_bank_lines(con, engagement, period) and not _missing(con, engagement, period)


def has_bank_lines(con: Any, engagement: dict[str, Any], period: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM bank_lines b JOIN source_files s USING (file_id) WHERE s.engagement_id = ? "
        "AND s.status = 'loaded' AND b.currency = 'INR' AND b.txn_date BETWEEN ? AND ? LIMIT 1",
        [engagement["engagement_id"], *_inside(con, engagement, period)],
    ).fetchone()
    return row is not None


def _missing(con: Any, engagement: dict[str, Any], period: str) -> str | None:
    vouchers = loaded_file(con, engagement["engagement_id"], "ledger_vouchers", period)
    if vouchers is None:
        return "no Ledger Vouchers are loaded"
    row = con.execute(
        "SELECT 1 FROM ledger_entries e JOIN ledger_accounts m ON m.ledger = e.ledger "
        "AND m.status = 'confirmed' WHERE e.file_id = ? AND list_contains(?, m.account) LIMIT 1",
        [vouchers[0], [*BANK_ACCOUNTS, *BORROWINGS]],
    ).fetchone()
    return None if row else "its Ledger Vouchers have no entries of a ledger confirmed as a bank"


def not_compared(con: Any, engagement: dict[str, Any], period: str) -> str | None:
    """Why the period's bank lines are not compared with the books; None when they are, or when
    there are none."""
    if not has_bank_lines(con, engagement, period):
        return None
    return _missing(con, engagement, period)


def bank_vs_ledger(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """The period's lines. E840 without rupee bank lines or a bank ledger's entries."""
    if not applies(con, engagement, period):
        why = _missing(con, engagement, period) or "no loaded statement has a rupee line"
        raise ReconCannotRun(f"{company} {period}: {why}; nothing recorded")
    data, inside = _data(con, engagement), _inside(con, engagement, period)
    lines: list[dict[str, Any]] = []
    for account in data.accounts:
        moves = [m for m in account.moves if inside[0] <= m.day <= inside[1]]
        if account.ledger is None:
            lines += [_unknown(company, account, moves)] if moves else []
        else:
            lines += _account_lines(data, account, moves, inside)
    for name, days in data.foreign.items():
        if any(inside[0] <= day <= inside[1] for day in days):
            lines.append(_aside(name, "a foreign-currency account: its books are in rupees"))
    taken = {a.ledger for a in data.accounts}
    for ledger in sorted(data.banks - taken):
        count = sum(1 for m in data.ledgers[ledger] if inside[0] <= m.day <= inside[1])
        if count:
            lines.append(_aside(ledger, f"{count} entries, no loaded statement is this ledger's"))
    vouchers = loaded_file(con, engagement["engagement_id"], "ledger_vouchers", period)
    first = min((m.file_id for a in data.accounts for m in a.moves), default=None)
    return Computed(lines, first, vouchers[0] if vouchers else None)


def _aside(key: str, note: str) -> dict[str, Any]:
    return make_line("coverage", key, None, None, None, None, kind="not_reconciled", note=note)


def _unknown(company: str, account: Account, moves: list[Move]) -> dict[str, Any]:
    """The one line of an account no ledger is known for: the user names it or it is queried."""
    turnover = sum((abs(m.amount) for m in moves), ZERO)
    line = make_line(
        "bank", account.name, turnover, None, moves[0].source, None,
        note=f"no bank ledger is known to be this account's ({len(moves)} lines, money in and out "
        "added up): the user says which (`fin playbook add --scope "
        f'{company} --rule bank_ledgers --value "{account.name}=<ledger>" --words "<the user\'s '
        'words>"`), or it is not in the books and needs a query',
    )  # fmt: skip
    return line | {"needs_query": True}


def _account_lines(
    data: Data, account: Account, moves: list[Move], inside: tuple[date, date]
) -> list[dict[str, Any]]:
    entries = [m for m in data.ledgers[account.ledger or ""] if inside[0] <= m.day <= inside[1]]
    booked = [m for m in entries if account.covers(m.day)]
    uncovered = [m for m in entries if not account.covers(m.day) and m.found is None]
    left = sum((m.amount for m in moves), ZERO)
    right = sum((m.amount for m in booked), ZERO)
    agreed = sum(1 for m in moves if m.found)
    across = sum(1 for m in moves if m.found and not inside[0] <= m.found.day <= inside[1])
    across += sum(1 for m in booked if m.found and not inside[0] <= m.found.day <= inside[1])
    note = (
        f"{agreed} of {len(moves)} bank lines and {sum(1 for m in booked if m.found)} of "
        f"{len(booked)} entries agree by amount within {data.window} days (ledger: "
        f"{account.chosen})"
    )
    if across:
        note += f"; {across} are in the bank and in the books in different periods"
    out = [
        make_line(
            "account", account.name, left, right, None, None, ledger=account.ledger,
            kind=kind_of(left, right), note=note,
        )
    ]  # fmt: skip
    if uncovered:
        total = sum((m.amount for m in uncovered), ZERO)
        said = f"{len(uncovered)} entries, net {rupees(total)}, on days no loaded statement covers"
        out.append(_aside(account.ledger or "", said))
    last = max(end for _, end in account.covered)
    for m in moves:
        if m.found is None:
            out.append(_detail(m, account, m.amount, None, m.text))
    for m in booked:
        if m.found is None:
            late = 0 <= (last - m.day).days <= data.window
            more = "; booked just before the statement ends: it may clear after it" if late else ""
            out.append(_detail(m, account, None, m.amount, m.text + more))
    return out


def _detail(
    m: Move, account: Account, left: Decimal | None, right: Decimal | None, note: str
) -> dict[str, Any]:
    line = make_line(
        "bank", m.source, left, right, m.source if right is None else None,
        m.source if left is None else None, ledger=account.ledger, note=note.strip() or None,
    )  # fmt: skip
    return line | {"party": m.party, "line_date": m.day}

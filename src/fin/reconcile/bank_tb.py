"""bank_vs_tb (docs/diligence.md, "Bank matching"): each INR bank account's closing balance on a
period's last day against its own ledger in the trial balance, one line per account.

An account's ledger is the one bank_vs_ledger pairs it with (`bank_ledger.chosen`), else the one the
rule `bank_ledgers` or the account number in a ledger's name gives (`bank_ledger.by_name`), else the
only one left with its balance, else the only one left on its side: cash and bank for money in the
bank, borrowings for money owed. A balance owed is negative, as the trial balance has it, also when
the statement prints it without a sign (an overdraft or loan whose rows run the other way: opening
less credits plus debits is its closing balance). An account with no ledger is one line for the
user. A bank ledger with a balance at or above the query threshold and no statement is a line that
needs a query (level `ledger`). The other cash and bank ledgers no statement is of (cash in hand,
deposits, smaller balances) and such borrowings are named in a coverage line, never compared. A
foreign-currency account is not compared (no rate in the trial balance), whatever day its
statements end.
Nothing here changes company data to make a line tie.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.diligence.engagement import rupees
from fin.playbook import values
from fin.reconcile import bank_ledger, bank_lines
from fin.reconcile.bank import BANK_ACCOUNTS
from fin.reconcile.base import Computed, make_line

NAME = "bank_vs_tb"
NO_LEDGER = (
    "no cash or bank ledger of the trial balance is confirmed (`fin map ledgers`): the books "
    "side is unknown"
)
NO_STATEMENT = re.compile(
    r"\Acash(?: a/c| account)?(?:\n|\Z)|\bcash[ -](?:in|on)[ -]hand\b"
    r"|\bpetty cash\b|\bimprest\b"
    r"|\bdeposits?\b|\bfdr?s?\b",
    re.I,
)
STATEMENTS = """
SELECT b.file_id, s.file_name, b.account, b.currency,
    CASE WHEN NOT b.ties AND b.opening_balance - b.total_credits + b.total_debits
        = b.closing_balance THEN -b.closing_balance ELSE b.closing_balance END
FROM bank_statements b JOIN source_files s USING (file_id)
WHERE s.status = 'loaded' AND s.engagement_id = ? AND b.period_end = ? AND (b.ties OR EXISTS (
    SELECT 1 FROM findings f
    WHERE f.file_id = b.file_id AND f.check_name = 'bank_tie' AND f.status = 'accepted'))
QUALIFY row_number() OVER (PARTITION BY b.bank, b.account, b.currency ORDER BY b.file_id DESC) = 1
ORDER BY b.file_id
"""
FOREIGN = """
SELECT DISTINCT b.account FROM bank_statements b JOIN source_files s USING (file_id)
WHERE s.status = 'loaded' AND s.engagement_id = ? AND b.currency <> 'INR' ORDER BY 1
"""
LEDGERS = """
SELECT any_value(t.sheet), string_agg(t."row", ', ' ORDER BY t."row"), t.ledger,
    sum(t.closing_debit - t.closing_credit), any_value(m.account),
    t.ledger || chr(10) || any_value(concat_ws(' ', t.group_name, t.parent_group))
FROM trial_balance t
LEFT JOIN ledger_accounts m ON m.ledger = t.ledger AND m.status = 'confirmed'
WHERE t.file_id = ? AND t.row_type = 'ledger' GROUP BY t.ledger ORDER BY min((t.sheet, t."row"))
"""
Ledger = tuple[str, str, str, Decimal, str | None, str]


def _statements(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], end: Any) -> list[Any]:
    """The statements ending on `end`, the latest per account: file id and name, account, currency
    and closing balance (negative when owed)."""
    return con.execute(STATEMENTS, [engagement["engagement_id"], end]).fetchall()


def _trial_balance(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str
) -> tuple[int, str] | None:
    return con.execute(
        "SELECT file_id, file_name FROM source_files WHERE engagement_id = ? AND period = ? "
        "AND kind = 'trial_balance' AND status = 'loaded'",
        [engagement["engagement_id"], period],
    ).fetchone()


def _end(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> Any:
    bounds = bank_lines.period_bounds(con, engagement)
    return bounds[period][1] if period in bounds else None


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    """A trial balance for the period and INR statements ending on its last day."""
    end = _end(con, engagement, period)
    return _trial_balance(con, engagement, period) is not None and any(
        row[3] == "INR" for row in _statements(con, engagement, end)
    )


def _choose(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    statements: list[Any],
    ledgers: dict[str, Ledger],
) -> dict[str, tuple[str, str]]:
    """account -> (its ledger in the trial balance, how it was chosen)."""
    out = {
        account: pair
        for account, pair in bank_ledger.chosen(con, engagement).items()
        if pair[0] in ledgers and any(s[2] == account for s in statements)
    }

    def left() -> tuple[list[Any], dict[str, Ledger]]:
        taken = {ledger for ledger, _ in out.values()}
        return (
            [s for s in statements if s[2] not in out],
            {name: row for name, row in ledgers.items() if name not in taken},
        )

    waiting, free = left()
    out |= bank_ledger.by_name(con, [s[2] for s in waiting], set(free))
    said = bank_ledger.stated(con)
    waiting, free = left()
    for s in waiting:
        same = [n for n, row in free.items() if row[3] == s[4] and not NO_STATEMENT.search(n)]
        alone = sum(1 for other in waiting if other[4] == s[4]) == 1
        if len(same) == 1 and alone and s[2] not in said:
            out[s[2]] = (same[0], "the same balance")
    waiting, free = left()
    if len(waiting) == 1 and waiting[0][2] not in said:
        books = bank_ledger.BORROWINGS if waiting[0][4] < 0 else BANK_ACCOUNTS
        alone = [n for n, r in free.items() if r[4] in books and not NO_STATEMENT.search(r[5])]
        if len(alone) == 1:
            out[waiting[0][2]] = (alone[0], "the only bank ledger left")
    return out


def bank_vs_tb(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """A line per account, then per bank ledger with no statement and a balance at or above the
    threshold, then the other ledgers with none. E840 when there is no trial balance
    or no INR statement ending on the period's last day."""
    end = _end(con, engagement, period)
    found, tb = _statements(con, engagement, end), _trial_balance(con, engagement, period)
    statements = [s for s in found if s[3] == "INR"]
    if tb is None or not statements:
        raise ReconCannotRun(
            f"{company} {period}: needs a loaded trial balance and an INR bank statement ending "
            f"{end}; nothing recorded"
        )
    rows: list[Ledger] = con.execute(LEDGERS, [tb[0]]).fetchall()
    unmapped = sum(1 for row in rows if row[4] is None)
    mine = {r[2]: r for r in rows if r[4] in (*BANK_ACCOUNTS, *bank_ledger.BORROWINGS)}
    chosen = _choose(con, engagement, statements, mine)
    threshold = values.query_threshold(con)
    lines = []
    for _, file_name, account, _, closing in statements:
        ledger, how = chosen.get(account, (None, ""))
        row = mine[ledger] if ledger else None
        notes = [_note(company, account, how, bool(mine))]
        if unmapped:
            notes.append(f"{unmapped} trial balance ledgers not mapped yet: no query until then")
        line = make_line(
            "balance", account, closing, row[3] if row else None, f"{file_name} closing balance",
            f"{tb[1]} {row[0]}!{row[1]}" if row else None, ledger=ledger,
            kind=None if mine else "not_reconciled", note="; ".join(notes),
        )  # fmt: skip
        large = line["difference"] is not None and abs(line["difference"]) >= threshold
        line["needs_query"] = line["kind"] != "matched" and large and not unmapped
        lines.append(line)
    taken = {ledger for ledger, _ in chosen.values()}
    free = {name: row for name, row in mine.items() if name not in taken and row[3]}
    foreign = [a for (a,) in con.execute(FOREIGN, [engagement["engagement_id"]]).fetchall()]
    named = {ledger for ledger, _ in bank_ledger.by_name(con, foreign, set(free)).values()}
    alone = {
        name: row
        for name, row in free.items()
        if row[4] in BANK_ACCOUNTS and abs(row[3]) >= threshold
        and name not in named and not NO_STATEMENT.search(row[5])
    }  # fmt: skip
    lines += [_no_statement(company, row, tb[1], end, not unmapped) for row in alone.values()]
    lines += _aside(
        len(found) - len(statements), {n: row for n, row in free.items() if n not in alone}, end
    )
    return Computed(lines, statements[0][0], tb[0], unmapped)


def _note(company: str, account: str, how: str, mapped: bool) -> str:
    if not mapped:
        return NO_LEDGER
    if how:
        return f"its ledger: {how}"
    return (
        "no ledger is known to be this account's: the user says which (`fin playbook add --scope "
        f'{company} --rule bank_ledgers --value "{account}=<ledger>"`), or it needs a query'
    )


def _no_statement(
    company: str, row: Ledger, file_name: str, end: date, mapped: bool
) -> dict[str, Any]:
    sheet, rows, ledger, balance = row[:4]
    note = (
        f"no rupee statement that ends on {end} and ties is this ledger's: load it, say whose it "
        f"is (`fin playbook add --scope {company} --rule bank_ledgers`), or it needs a query"
    )
    line = make_line(
        "ledger", ledger, None, balance, None, f"{file_name} {sheet}!{rows}", ledger=ledger,
        note=note,
    )  # fmt: skip
    return line | {"needs_query": mapped}


def _aside(foreign: int, ledgers: dict[str, Ledger], end: date) -> list[dict[str, Any]]:
    """The coverage lines: the other ledgers no statement is of, and foreign accounts."""
    named = [f"{name} {rupees(row[3])}" for name, row in ledgers.items()]
    without = f"not compared, no rupee statement that ends on {end} and ties is theirs: "
    said = {
        "no statement": without + "; ".join(named) if named else "",
        "foreign currency": f"{foreign} foreign-currency accounts not compared" if foreign else "",
    }
    return [
        make_line("coverage", key, None, None, None, None, kind="not_reconciled", note=note)
        for key, note in said.items() if note
    ]  # fmt: skip

"""The bank statement lines of an engagement (SPEC-19), for the bank forensic tests.

Each loaded statement (`bank_statements`, `bank_lines`) is kept with its lines in file order (sheet
or page, then row; a statement printed newest first is read in reverse, oldest first), its
account token (`ACCT-0001`, SPEC-17) and its period. A line's party is the register token of the
first customer or vendor its remarks or reference name (`fin.diligence.mask.Parties`, as the bank
reconciliation reads them). Remarks are as filed.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.diligence.mask import Parties, party_tokens
from fin.forensic.registry import Flag
from fin.reconcile.bank_lines import period_bounds, period_of

ZERO = Decimal(0)


def money(value: Decimal) -> str:
    return f"₹{value:,.2f}"


@dataclass(frozen=True)
class BankLine:
    file_id: int
    file_name: str
    sheet: str
    page: int | None
    row: int
    account: str
    day: date
    remarks: str
    reference: str
    debit: Decimal
    credit: Decimal
    balance: Decimal | None
    party: str | None

    @property
    def side(self) -> str:
        return "debit" if self.debit else "credit"

    @property
    def amount(self) -> Decimal:
        return self.debit or self.credit

    @property
    def text(self) -> str:
        return f"{self.remarks} {self.reference}".strip()

    @property
    def source(self) -> str:
        return f"{self.file_name} {self.sheet}!{self.row}"

    def flag(self, reason: str, amount: Decimal | None = None, party: str | None = None) -> Flag:
        return Flag(
            self.file_id,
            self.sheet,
            self.row,
            self.source,
            reason,
            amount if amount is not None else self.amount,
            entry_date=self.day,
            page=self.page,
            account=self.account,
            party=party,
        )


@dataclass(frozen=True)
class Statement:
    """One loaded statement: its period (the engagement's: `FY25-FY26` across a year end), the
    dates it covers, its opening balance and its lines in file order."""

    file_id: int
    file_name: str
    period: str
    account: str
    start: date
    end: date
    opening: Decimal
    lines: tuple[BankLine, ...]
    currency: str = "INR"
    chain: tuple[BankLine, ...] = ()

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    @property
    def rows(self) -> tuple[BankLine, ...]:
        return self.chain or self.lines


def order(line: BankLine, statement: Statement) -> tuple[Any, ...]:
    """A line's place among an account's lines, whatever order the files were loaded in."""
    return (line.day, statement.start, statement.end, line.file_name, line.sheet, line.row)


@dataclass
class Bank:
    """The rupee statements the tests read. A statement in another currency is left out (the
    thresholds are rupees, and a flag's amount is stored in rupees) and named by `left_out`."""

    statements: list[Statement]
    bounds: dict[str, tuple[date, date]]
    foreign: list[Statement] = field(default_factory=list)
    stub: str | None = None

    def on(self, day: date) -> str | None:
        """The engagement period of a line's date (`fin.reconcile.bank_lines.period_of`); None
        outside the engagement: such a line is in no period's tests."""
        return period_of(day, self.bounds, self.stub)

    def holds(self, st: Statement, period: str) -> bool:
        """Whether the statement is the period's or has a line dated in it (across a year end)."""
        return st.period == period or any(self.on(x.day) == period for x in st.rows)

    def home(self, st: Statement) -> str:
        """The one period whose row checks cover the statement: that of its latest line in the
        engagement (a statement across a year end is checked once), else its own."""
        return next((p for x in reversed(st.rows) if (p := self.on(x.day))), st.period)

    def left_out(self, period: str) -> str | None:
        found = [s for s in self.foreign if self.holds(s, period)]
        names = ", ".join(
            f"{s.account} ({s.currency}) {s.start:%d-%b-%Y} to {s.end:%d-%b-%Y}" for s in found
        )
        return f"the statement {names}: not in rupees, like the thresholds" if found else None

    def of(self, period: str) -> list[Statement]:
        return [s for s in self.statements if self.holds(s, period)]

    def checked_in(self, period: str) -> list[Statement]:
        """The statements whose row checks run in the period (`home`)."""
        return [s for s in self.statements if self.home(s) == period]

    def lines(self, period: str) -> list[BankLine]:
        """The lines dated in the period; a line outside the engagement is in none (as in
        `fin.reconcile.bank_lines`)."""
        return [x for s in self.of(period) for x in s.lines if self.on(x.day) == period]

    def account(self, account: str) -> list[tuple[BankLine, Statement]]:
        """Every line of the account, in date order (then by statement and row)."""
        found = [(x, s) for s in self.statements if s.account == account for x in s.lines]
        return sorted(found, key=lambda pair: order(*pair))

    def accounts(self) -> set[str]:
        return {s.account for s in self.statements}

    def next(self, period: str) -> str | None:
        """The engagement period that starts the day after this one ends."""
        end = self.bounds[period][1]
        return next((p for p, (a, _) in self.bounds.items() if (a - end).days == 1), None)


STATEMENTS = """
SELECT b.file_id, s.file_name, s.period, b.account, b.period_start, b.period_end,
    b.opening_balance, b.opening_from, b.currency
FROM bank_statements b JOIN source_files s USING (file_id)
WHERE s.status = 'loaded' AND s.engagement_id = ? ORDER BY b.file_id
"""
LINES = """
SELECT sheet, page, "row", account, txn_date, coalesce(remarks, ''), coalesce(reference, ''),
    debit, credit, balance
FROM bank_lines WHERE file_id = ? AND (debit <> 0 OR credit <> 0 OR balance IS NOT NULL)
ORDER BY page NULLS FIRST, sheet, "row"
"""


def oldest_first(lines: list[BankLine]) -> list[BankLine]:
    """A statement's rows oldest first: one printed newest first (its first row dated after its
    last) is reversed, so its balance chain and date order are checked as the bank kept them; each
    row keeps its sheet!row."""
    return lines[::-1] if len(lines) > 1 and lines[0].day > lines[-1].day else lines


def chain_opening(printed: list[BankLine], opening: Decimal, opening_from: str) -> Decimal:
    """The balance before the oldest row. The loader takes an opening missing from the header from
    the first row printed; for a statement printed newest first that row is the newest, so the
    opening is taken again from the oldest row (its balance less its credit plus its debit)."""
    oldest = oldest_first(printed)[0] if printed else None
    if opening_from != "rows" or oldest is None or oldest is printed[0] or oldest.balance is None:
        return opening
    return oldest.balance - oldest.credit + oldest.debit


def file_ids(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[int]:
    return [
        f
        for (f,) in con.execute(
            "SELECT file_id FROM source_files WHERE engagement_id = ? AND kind = 'bank' "
            "AND status = 'loaded' ORDER BY file_id",
            [engagement_id],
        ).fetchall()
    ]


def bank_hash(con: duckdb.DuckDBPyConnection, engagement_id: int) -> str:
    """sha256 of the loaded statements' contents and the party tokens a reason can name."""
    ids = file_ids(con, engagement_id)
    marks = ", ".join("?" for _ in ids) or "NULL"
    files = con.execute(
        f"SELECT file_id, sha256 FROM source_files WHERE file_id IN ({marks}) "  # noqa: S608
        "ORDER BY file_id",
        ids,
    ).fetchall()
    text = json.dumps([files, party_tokens(con)], default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> Bank:
    parties = Parties(con)
    statements, foreign = [], []
    bounds = period_bounds(con, engagement)
    rows = con.execute(STATEMENTS, [engagement["engagement_id"]]).fetchall()
    for file_id, name, period, account, start, end, opening, opening_from, currency in rows:
        chain = []
        for sheet, page, row, acct, day, remarks, reference, debit, credit, balance in con.execute(
            LINES, [file_id]
        ).fetchall():
            party = parties.find(f"{reference} {remarks}")
            line = BankLine(
                file_id, name, sheet, page, row, acct, day, remarks, reference, debit, credit,
                balance, party,
            )  # fmt: skip
            chain.append(line)
        opening = chain_opening(chain, opening, opening_from)
        chain = oldest_first(chain)
        lines = tuple(x for x in chain if x.debit or x.credit)
        st = Statement(
            file_id, name, period, account, start, end, opening, lines, currency, tuple(chain)
        )
        (statements if currency == "INR" else foreign).append(st)
    return Bank(statements, bounds, foreign, engagement.get("stub"))

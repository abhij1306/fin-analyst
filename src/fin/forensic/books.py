"""The Ledger Vouchers lines of an engagement's periods, the vouchers rebuilt from them, and the
register invoice lines by period (SPEC-20; parties as tokens, joined to ledgers through
`fin.diligence.mask.Parties`).

Each voucher appears once in the block of every ledger it touches, so the lines of one file with the
same voucher type, number and date are one voucher (docs/decisions/README.md, "Forensic tests"); a
line with no voucher number is a voucher of its own (it is never joined to another blank). A
rebuilt voucher whose debits do not equal its credits is not whole: the voucher tests leave it out
and count it. `particulars` is never read.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Any

import duckdb

from fin.diligence.mask import Parties, party_tokens
from fin.forensic import bank as forensic_bank
from fin.forensic.registry import Flag, ForensicTest
from fin.playbook.rule_kinds import THRESHOLD
from fin.reconcile import periods_of
from fin.reconcile.base import loaded_file

ZERO = Decimal(0)


def names_of(types: tuple[str, ...]) -> set[str]:
    """A voucher type setting as the names it matches: case and surrounding spaces ignored."""
    return {t.strip().casefold() for t in types}


@dataclass(frozen=True)
class Line:
    file_id: int
    file_name: str
    sheet: str
    row: int
    ledger: str
    entry_date: date
    voucher_type: str | None
    voucher_no: str | None
    debit: Decimal
    credit: Decimal

    @property
    def side(self) -> str:
        return "debit" if self.debit else "credit"

    @property
    def amount(self) -> Decimal:
        return self.debit or self.credit

    @property
    def source(self) -> str:
        return f"{self.file_name} {self.sheet}!{self.row}"

    @property
    def voucher_text(self) -> str:
        """The voucher as filed: 'Journal JV/7', 'a Journal voucher with no number'."""
        kind, number = (self.voucher_type or "").strip(), (self.voucher_no or "").strip()
        if not number:
            return (
                f"a {kind} voucher with no number" if kind else "a voucher with no type or number"
            )
        return f"{kind} {number}" if kind else f"voucher {number} (no type)"

    @property
    def voucher_key(self) -> tuple[Any, ...]:
        """A blank voucher number is not an identity: such a line is a voucher of its own."""
        if not (self.voucher_no or "").strip():
            return (self.file_id, self.sheet, self.row)
        return (self.file_id, self.voucher_type, self.voucher_no, self.entry_date)

    def flag(self, reason: str, amount: Decimal | None = None) -> Flag:
        return Flag(
            self.file_id,
            self.sheet,
            self.row,
            self.source,
            reason,
            amount if amount is not None else self.amount,
            self.ledger,
            self.voucher_type,
            self.voucher_no,
            self.entry_date,
        )


@dataclass(frozen=True)
class Invoice:
    """A register line: kind 'sales' or 'purchase', the party's token, Amount in Rs."""

    file_id: int
    file_name: str
    sheet: str
    row: int
    kind: str
    party: str | None
    number: str
    day: date
    amount: Decimal

    @property
    def source(self) -> str:
        return f"{self.file_name} {self.sheet}!{self.row}"

    def flag(self, reason: str, amount: Decimal | None = None) -> Flag:
        return Flag(
            self.file_id,
            self.sheet,
            self.row,
            self.source,
            reason,
            amount if amount is not None else self.amount,
            voucher_no=self.number,
            entry_date=self.day,
            party=self.party,
        )


@dataclass(frozen=True)
class Asset:
    """A fixed-asset register row with an addition: what it says was bought."""

    file_id: int
    file_name: str
    sheet: str
    row: int
    asset_id: str
    description: str
    asset_class: str
    amount: Decimal


@dataclass
class Voucher:
    lines: list[Line]

    @property
    def whole(self) -> bool:
        return sum((x.debit for x in self.lines), ZERO) == sum((x.credit for x in self.lines), ZERO)

    @property
    def first(self) -> Line:
        return self.lines[0]


@dataclass
class Books:
    """What the engagement has loaded: per period, its Ledger Vouchers file (file_id, name, first
    day, last day), lines and the Tally group of each ledger (from the period's trial balance), and
    the confirmed ledger mappings; the register lines and the assets added by period, and the party
    tokens."""

    periods: list[str]
    files: dict[str, tuple[int, str, date, date]]
    lines: dict[str, list[Line]]
    groups: dict[str, dict[str, str]]
    accounts: dict[str, str]
    data_hash: str
    loaded: dict[str, set[str]] = field(default_factory=dict)
    invoices: dict[str, list[Invoice]] = field(default_factory=dict)
    parties: Parties | None = None
    assets: dict[str, list[Asset]] = field(default_factory=dict)
    _vouchers: dict[str, list[Voucher]] = field(default_factory=dict)
    bank: forensic_bank.Bank | None = None
    bank_hash: str = ""

    def hash_for(self, test: ForensicTest) -> str:
        """The data a test reads, as one hash: the bank statements for a bank test, else the
        Ledger Vouchers, trial balances and confirmed mappings."""
        return self.bank_hash if "bank" in test.kinds else self.data_hash

    def earlier(self, period: str) -> list[str]:
        """The engagement's periods before this one (they are in order)."""
        return self.periods[: self.periods.index(period)]

    def previous(self, period: str) -> str | None:
        """The loaded period that ends last before this one starts."""
        start = self.files[period][2]
        before = [p for p, f in self.files.items() if f[3] < start]
        return max(before, key=lambda p: self.files[p][3]) if before else None

    def next(self, period: str) -> str | None:
        """The loaded period starting the day after this one ends (a skipped year is not next)."""
        end = self.files[period][3]
        return next((p for p, f in self.files.items() if (f[2] - end).days == 1), None)

    def vouchers(self, period: str) -> list[Voucher]:
        if period not in self._vouchers:
            grouped: dict[tuple[Any, ...], list[Line]] = {}
            for line in self.lines.get(period, []):
                grouped.setdefault(line.voucher_key, []).append(line)
            self._vouchers[period] = [Voucher(lines) for lines in grouped.values()]
        return self._vouchers[period]


@dataclass
class Context:
    """One test on one period: the books, the settings, the query threshold and the credit terms in
    days (the playbook rules query_threshold and invoice_due_days)."""

    books: Books
    period: str
    settings: dict[str, Any]
    threshold: Decimal
    credit_days: int

    @property
    def lines(self) -> list[Line]:
        return self.books.lines.get(self.period, [])

    @property
    def start(self) -> date:
        return self.books.files[self.period][2]

    @property
    def end(self) -> date:
        return self.books.files[self.period][3]

    unmapped: set[str] = field(default_factory=set)

    @cached_property
    def min_amount(self) -> Decimal:
        value = self.settings["min_amount"]
        return self.threshold if value == THRESHOLD else Decimal(value)

    @property
    def near(self) -> Decimal:
        """The share of a threshold from which a miss counts as near (the rule near_miss)."""
        return Decimal(self.settings["near_miss"])

    def of_types(self, line: Line, key: str) -> bool:
        """Whether the line's voucher type is one the setting `key` names (case and surrounding
        spaces ignored)."""
        return (line.voucher_type or "").strip().casefold() in names_of(self.settings[key])

    def journal(self, line: Line) -> bool:
        return self.of_types(line, "journal_types")

    def account(self, ledger: str) -> str:
        """The confirmed account of a ledger, else the ledger itself (kept in `unmapped`: the run
        says how many ledgers and lines a test could not classify)."""
        found = self.books.accounts.get(ledger)
        if found is None:
            self.unmapped.add(ledger)
            return ledger
        return found

    def party(self, ledger: str) -> str | None:
        """The register token of a ledger that is a register customer or vendor."""
        return self.books.parties.token(ledger) if self.books.parties else None

    def invoices(self, kind: str, period: str | None = None) -> list[Invoice]:
        """The register lines of a kind dated in the period (default this one)."""
        return [x for x in self.books.invoices.get(period or self.period, []) if x.kind == kind]

    def whole_vouchers(self) -> tuple[list[Voucher], int]:
        """(the period's whole vouchers, how many are not whole)."""
        all_ = self.books.vouchers(self.period)
        whole = [v for v in all_ if v.whole]
        return whole, len(all_) - len(whole)


def _hash(con: duckdb.DuckDBPyConnection, file_ids: list[int]) -> str:
    """sha256 of the loaded files' contents, the confirmed mappings and the party tokens (a new
    customer or vendor whose name is a ledger changes what the counterparty tests find)."""
    marks = ", ".join("?" for _ in file_ids) or "NULL"
    files = con.execute(
        f"SELECT file_id, sha256 FROM source_files WHERE file_id IN ({marks}) "  # noqa: S608
        "ORDER BY file_id",
        file_ids,
    ).fetchall()
    maps = con.execute(
        "SELECT ledger, account FROM ledger_accounts WHERE status = 'confirmed' ORDER BY ledger"
    ).fetchall()
    text = json.dumps([files, maps, party_tokens(con)], default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def without_lines(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> Books:
    """The books with their hashes and no lines (`fin forensic status`)."""
    return load(con, engagement, lines=False)


def load(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], lines: bool = True) -> Books:
    eid = engagement["engagement_id"]
    periods = periods_of(engagement)
    files: dict[str, tuple[int, str, date, date]] = {}
    trial: dict[str, int] = {}
    for period in periods:
        if found := loaded_file(con, eid, "ledger_vouchers", period):
            files[period] = found
        if tb := loaded_file(con, eid, "trial_balance", period):
            trial[period] = tb[0]
    registers = [
        file_id
        for (file_id,) in con.execute(
            "SELECT file_id FROM source_files WHERE engagement_id = ? AND kind IN ('registers', "
            "'fixed_assets') AND status = 'loaded'",
            [eid],
        ).fetchall()
    ]
    kinds: dict[str, set[str]] = {}
    for kind, period in con.execute(
        "SELECT DISTINCT kind, period FROM source_files WHERE engagement_id = ? "
        "AND status = 'loaded' AND period IS NOT NULL",
        [eid],
    ).fetchall():
        kinds.setdefault(period, set()).add(kind)
    books = Books(
        periods,
        files,
        {},
        {},
        dict(
            con.execute(
                "SELECT ledger, account FROM ledger_accounts WHERE status = 'confirmed'"
            ).fetchall()
        ),
        _hash(con, sorted([f[0] for f in files.values()] + list(trial.values()) + registers)),
        kinds,
        bank_hash=forensic_bank.bank_hash(con, eid),
    )
    if not lines:
        return books
    books.bank = forensic_bank.load(con, engagement)
    books.parties = Parties(con)
    for row in con.execute(
        'SELECT r.file_id, f.file_name, r.sheet, r."row", r.kind, '
        "CASE r.kind WHEN 'sales' THEN r.customer ELSE r.vendor END, r.invoice_no, "
        "r.invoice_date, r.amount_inr, r.period FROM register_lines r JOIN source_files f "
        "USING (file_id) WHERE f.engagement_id = ? AND f.kind = 'registers' "
        "AND f.status = 'loaded' AND r.amount_inr <> 0 "
        'ORDER BY r.invoice_date, r.file_id, r.sheet, r."row"',
        [eid],
    ).fetchall():
        books.invoices.setdefault(row[-1], []).append(Invoice(*row[:-1]))
    for row in con.execute(
        'SELECT file_id, file_name, sheet, "row", asset_id, description, asset_class, additions, '
        "period FROM fixed_assets_current WHERE engagement_id = ? AND additions > 0 "
        'AND description IS NOT NULL ORDER BY file_id, sheet, "row"',
        [eid],
    ).fetchall():
        books.assets.setdefault(row[-1], []).append(Asset(*row[:-1]))
    for period, (file_id, name, _, _) in files.items():
        books.lines[period] = [
            Line(file_id, name, *row)
            for row in con.execute(
                'SELECT sheet, "row", ledger, entry_date, voucher_type, voucher_no, '
                "coalesce(debit, 0), coalesce(credit, 0) FROM ledger_entries WHERE file_id = ? "
                "AND (coalesce(debit, 0) <> 0 OR coalesce(credit, 0) <> 0) "
                'AND entry_date IS NOT NULL ORDER BY sheet, "row"',
                [file_id],
            ).fetchall()
        ]
    for period, file_id in trial.items():
        books.groups[period] = dict(
            con.execute(
                "SELECT ledger, any_value(group_name) FROM trial_balance WHERE file_id = ? "
                "AND row_type = 'ledger' AND group_name IS NOT NULL GROUP BY ledger",
                [file_id],
            ).fetchall()
        )
    return books

"""How a register's invoices meet the books' vouchers (`registers.py`), in this order:

1. the invoice number is the voucher number;
2. the voucher's narration gives a range of register numbers ("ZP/001 to ZP/261"): the party's
   invoices in the range, added up, are the posting (only those it names when they alone are);
3. the voucher's reference is the invoice number, or the register's own purchase or bill id;
4. a posting equals what is left of the party's invoices of its day, added up;
5. party and amount agree, at most the rule `match_window_days` apart.

A voucher counts for its lines on the register's ledgers (`Spec.accounts`). The register can hold
invoices the books post elsewhere (scrap in other income, job work in other expenses, a machine in
fixed assets), so an invoice whose number or reference finds a voucher takes its lines on
`Spec.elsewhere` too: when it has no other, or when only then the two sides agree.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.diligence.mask import Parties
from fin.reconcile.base import ZERO

NUMBER = re.compile(r"[^\s,;:()]+")
TO = re.compile(r"\s*(to|till|upto|up to|through|-|\u2013)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class Spec:
    name: str
    kind: str
    party_column: str
    accounts: tuple[str, ...]
    elsewhere: tuple[str, ...]
    credit_side: bool
    what: str


@dataclass
class Doc:
    """One invoice (register) or voucher (books), its lines added up. `parts` are its lines
    (party, day, amount, (file, sheet)), `other` a voucher's lines on `Spec.elsewhere`."""

    key: str
    party: str | None
    day: date
    number: str = ""
    amount: Decimal = ZERO
    refs: list[tuple[str, str, int]] = field(default_factory=list)
    foreign: Decimal | None = None
    currency: str | None = None
    ids: set[str] = field(default_factory=set)
    reference: str = ""
    narration: str = ""
    parts: list[tuple[str | None, date, Decimal, tuple[str, str]]] = field(default_factory=list)
    other: list[tuple[str, Decimal, tuple[str, str, int]]] = field(default_factory=list)
    elsewhere: bool = False

    def add(self, party: str | None, day: date, amount: Decimal, ref: tuple[str, str, int]) -> None:
        self.amount += amount
        self.refs.append(ref)
        self.parts.append((party, day, amount, ref[:2]))

    def take_other(self) -> None:
        """Count the lines on the other ledgers too."""
        for _, amount, ref in self.other:
            self.add(self.party, self.day, amount, ref)
        self.elsewhere = True


Pair = tuple[Doc | None, Doc | None, str | None]

ENTRIES = """
SELECT e.sheet, e."row", e.entry_date, e.particulars, trim(e.voucher_no), e.debit, e.credit,
    e.voucher_type, e.ledger, trim(e.reference), e.narration, a.account
FROM ledger_entries e JOIN ledger_accounts a ON a.ledger = e.ledger AND a.status = 'confirmed'
WHERE e.file_id = ? AND list_contains(?, a.account) ORDER BY e.sheet, e."row"
"""
SAID = """
SELECT voucher_type, trim(voucher_no), entry_date,
    first(trim(reference) ORDER BY sheet, "row") FILTER (WHERE trim(reference) <> ''),
    first(narration ORDER BY sheet, "row") FILTER (WHERE trim(narration) <> '')
FROM ledger_entries WHERE file_id = ? AND voucher_no IS NOT NULL
GROUP BY ALL
"""
CREDITORS = """
SELECT DISTINCT voucher_type, trim(voucher_no), entry_date, ledger
FROM ledger_entries WHERE file_id = ? AND particulars IS NULL AND voucher_no IS NOT NULL
"""


def vouchers(
    con: duckdb.DuckDBPyConnection, file: tuple[int, str], spec: Spec, parties: Parties
) -> list[Doc]:
    """Books vouchers with a line on the register's ledgers or on `Spec.elsewhere`: lines of one
    type, number and date added up (Tally numbers each voucher type from 1), a line with no number
    on its own; its reference and narration are the first printed on any of its rows. The party is
    the particulars ledger as the registers know it, or, where the export
    has no particulars, the only register party among the voucher's ledgers."""
    accounts = [*spec.accounts, *spec.elsewhere]
    docs: dict[tuple[Any, ...], Doc] = {}
    for row in con.execute(ENTRIES, [file[0], accounts]).fetchall():
        sheet, line, day, particulars, number, debit, credit, kind, ledger = row[:9]
        reference, narration, account = row[9:]
        key = (kind, number, day) if number else (sheet, line)
        doc = docs.setdefault(
            key,
            Doc(
                number or "", parties.party(particulars), day, number or "",
                reference=reference or "", narration=narration or "",
            ),
        )  # fmt: skip
        amount = (credit - debit) if spec.credit_side else (debit - credit)
        if account in spec.accounts:
            doc.add(parties.party(particulars), day, amount, (file[1], sheet, line))
        else:
            doc.other.append((ledger, amount, (file[1], sheet, line)))
    if any(not (doc.reference and doc.narration) for doc in docs.values()):
        for *voucher, reference, narration in con.execute(SAID, [file[0]]).fetchall():
            doc = docs.get(tuple(voucher))
            if doc is not None:
                doc.reference = doc.reference or reference or ""
                doc.narration = doc.narration or narration or ""
    if any(doc.party is None for doc in docs.values()):
        named: dict[tuple[Any, ...], set[str]] = defaultdict(set)
        for kind, number, day, ledger in con.execute(CREDITORS, [file[0]]).fetchall():
            if token := parties.token(ledger):
                named[kind, number, day].add(token)
        for key, tokens in named.items():
            found = docs.get(key)
            if found is not None and found.party is None and len(tokens) == 1:
                [found.party] = tokens
                found.parts = [(found.party, *part[1:]) for part in found.parts]
    _name(docs)
    return list(docs.values())


def _name(docs: dict[tuple[Any, ...], Doc]) -> None:
    """A voucher number used twice, or none, is shown with the voucher's type and date."""
    shared = Counter(doc.number for doc in docs.values())
    for key, doc in docs.items():
        if not doc.number or shared[doc.number] > 1:
            kind = key[0] if doc.number else None
            doc.key = f"{doc.number or 'no number'} ({kind or 'voucher'} of {doc.day})"


class _Matcher:
    def __init__(self, register: list[Doc], books: list[Doc], spec: Spec) -> None:
        self.register, self.books, self.spec = register, books, spec
        self.used: set[int] = set()
        self.pairs: list[Pair] = []

    def left(self, docs: Iterable[Doc]) -> list[Doc]:
        return [doc for doc in docs if id(doc) not in self.used]

    def pair(self, docs: list[Doc], voucher: Doc, note: str | None = None) -> None:
        total = sum((doc.amount for doc in docs), ZERO)
        whole = voucher.amount + sum((amount for _, amount, _ in voucher.other), ZERO)
        if voucher.other and (not voucher.refs or whole == total != voucher.amount):
            voucher.take_other()
        self.used |= {id(voucher), *map(id, docs)}
        self.pairs.append((docs[0] if len(docs) == 1 else _together(docs, voucher), voucher, note))

    def numbers(self) -> None:
        found = _by(self.books, lambda v: [v.number])
        for doc in self.register:
            same = self._same(doc, self.left(found[doc.number]), doc.number)
            if same is not None:
                self.pair([doc], same)

    def references(self) -> None:
        found = _by(self.books, lambda v: [v.reference])
        for doc in self.left(self.register):
            for number in (doc.number, *sorted(doc.ids)):
                same = self._same(doc, self.left(found[number]), number)
                if same is not None:
                    self.pair([doc], same)
                    break

    def _same(self, doc: Doc, found: list[Doc], number: str) -> Doc | None:
        """The voucher of the invoice's number: the same vendor's, or for a sale the closest of
        those with its number; the register's own id is one invoice's, so a voucher that names no
        party has it. A number with no letter, or a voucher on other ledgers only, is not enough:
        the party or, for a sale, the amount must agree too."""
        own = number in doc.ids
        if self.spec.kind == "purchase":
            found = [v for v in found if v.party == doc.party or (own and v.party is None)]
        elif not any(c.isalpha() for c in number):
            found = [v for v in found if v.party == doc.party or v.amount == doc.amount]
        found = [v for v in found if v.refs or own or v.party == doc.party]
        return min(
            found,
            key=lambda v: (
                not v.refs, v.party != doc.party, v.amount != doc.amount,
                abs((v.day - doc.day).days),
            ),
            default=None,
        )  # fmt: skip

    def ranges(self) -> None:
        known = {doc.number for doc in self.register}
        parties = _by(self.left(self.register), lambda d: [d.party])
        for voucher in self.left(self.books):
            named = [n for n in NUMBER.findall(voucher.narration) if n in known]
            if len(named) < 2 or voucher.party is None:
                continue
            first, last = (len(named[0]), named[0]), (len(named[-1]), named[-1])
            docs = [
                doc for doc in self.left(parties[voucher.party])
                if first <= (len(doc.number), doc.number) <= last
            ]  # fmt: skip
            listed, said = [doc for doc in docs if doc.number in named], " to "
            between = voucher.narration.split(named[0], 1)[1].split(named[-1], 1)[0]
            whole = sum((doc.amount for doc in listed), ZERO) == voucher.amount
            if whole or not TO.fullmatch(between):
                docs, said = listed, " and " if len(listed) == 2 else " ... "
            if docs:
                note = f"{len(docs)} invoices, {named[0]}{said}{named[-1]}, in one voucher"
                self.pair(docs, voucher, note if len(docs) > 1 else None)

    def batches(self) -> None:
        days = _by(self.left(self.register), lambda d: [(d.party, d.day)])
        for voucher in self.left(self.books):
            docs = self.left(days[voucher.party, voucher.day]) if voucher.refs else []
            if len(docs) > 1 and sum((doc.amount for doc in docs), ZERO) == voucher.amount:
                self.pair(docs, voucher, f"{len(docs)} invoices of the day in one voucher")

    def amounts(self, window: int) -> None:
        books = sorted((v for v in self.books if v.refs), key=lambda d: (d.day, d.key))
        found = _by(self.left(books), lambda v: [(v.party, v.amount)])
        for doc in sorted(self.left(self.register), key=lambda d: (d.day, d.key)):
            near = (
                v for v in self.left(found[doc.party, doc.amount])
                if abs((v.day - doc.day).days) <= window
            )  # fmt: skip
            match = next(near, None)
            if match is not None:
                days = abs((match.day - doc.day).days)
                self.pair(
                    [doc],
                    match,
                    f"matched on party and amount, {days} days apart: the voucher number is "
                    f"{match.key}, not {doc.number}",
                )


def _by(docs: Iterable[Doc], keys: Any) -> dict[Any, list[Doc]]:
    out: dict[Any, list[Doc]] = defaultdict(list)
    for doc in docs:
        for key in keys(doc):
            if key:
                out[key].append(doc)
    return out


def _together(docs: list[Doc], voucher: Doc) -> Doc:
    """The invoices of one posting as one line, named as the voucher."""
    out = Doc(voucher.key, voucher.party, voucher.day)
    out.amount = sum((doc.amount for doc in docs), ZERO)
    out.refs = [ref for doc in docs for ref in doc.refs]
    return out


def pairs(register: list[Doc], books: list[Doc], spec: Spec, window: int) -> list[Pair]:
    """Every invoice and every voucher on the register's ledgers once, paired where one of the
    module's rules finds the other side."""
    match = _Matcher(register, books, spec)
    match.numbers()
    match.ranges()
    match.references()
    match.batches()
    match.amounts(window)
    out = match.pairs + [(doc, None, None) for doc in match.left(register)]
    out += [(None, voucher, None) for voucher in match.left(books) if voucher.refs]
    return sorted(out, key=lambda p: ((p[0] or p[1]).day, (p[0] or p[1]).key))  # type: ignore[union-attr]

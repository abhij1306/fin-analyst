"""Bank receipts against sales invoices: the fixed matching passes (docs/diligence.md, "Bank
matching").

No fuzzy or ML matching. Receipts (bank credits) and invoices (a register invoice's lines added up)
are matched in this order, and each group records the pass that made it:

  confirmed           a match Claude proposed and the user confirmed (applied first; those that
                      pay lines of one invoice are one group);
  reference           the invoice number is in the receipt's reference or remarks as whole tokens
                      (a number with no letter only when the party or the amount agrees too): what
                      name each other is one group, taken here when the amounts agree;
  party_amount_date   the receipt names the invoice's customer and is its amount, dates at most the
                      window apart; the oldest open invoice of that amount first;
  party_oldest        the receipt names the customer and is the sum of 2 to `RUN` of its open
                      invoices next to each other by date, when only one such run adds up;
  reference           what still names an invoice and does not agree: the difference is a line.

A receipt that names an invoice is only matched to a group holding that invoice.

An amount agrees when it is, to a rupee per invoice, what the customer owes under one of `TERMS`: in
rupees Amount in Rs plus the register's GST (or, when the register has none, plus nothing or GST at
a statutory rate), less nothing or TDS at a statutory rate on Amount in Rs. A foreign-currency
receipt is compared with the Amount of an invoice in that currency only, exactly. What is left over
is unmatched.
"""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from itertools import product
from typing import cast

Key = tuple[int, str, int]
Row = tuple[Key, Decimal, Decimal]
WORD = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
RUN = 6
RUPEE = Decimal(1)
USUAL = 0.2


@dataclass(frozen=True)
class Receipt:
    key: Key
    day: date
    currency: str
    amount: Decimal
    party: str | None
    text: str


@dataclass(frozen=True)
class Invoice:
    """A register invoice; `rows` are its lines (key, Amount, Amount in Rs) when it has several."""

    key: Key
    day: date
    currency: str
    amount: Decimal
    amount_inr: Decimal
    party: str | None
    number: str
    tax: Decimal | None = None
    rows: tuple[Row, ...] = ()

    @property
    def lines(self) -> tuple[Row, ...]:
        return self.rows or ((self.key, self.amount, self.amount_inr),)

    @cached_property
    def due_inr(self) -> Decimal:
        """What the customer owes in rupees: Amount in Rs plus its GST (Amount in Rs alone when the
        register has no GST for the invoice: `tax` None)."""
        return self.amount_inr + (self.tax or 0)


@dataclass(frozen=True)
class Terms:
    """How a receipt's amount follows from an invoice: the GST rate the register does not give and
    the TDS the customer kept back, both on Amount in Rs."""

    gst: Decimal = Decimal(0)
    tds: Decimal = Decimal(0)

    @property
    def kind(self) -> str:
        return "tds" if self.tds else "gst" if self.gst else "matched"

    @property
    def text(self) -> str:
        parts = (("GST", self.gst), ("less TDS", self.tds))
        return " ".join(f"{name} {float(rate * 100):g}%" for name, rate in parts if rate)

    def owed(self, inv: Invoice, currency: str) -> Decimal | None:
        """What the invoice brings in `currency` under these terms; None when they do not apply."""
        if currency != "INR":
            return inv.amount if inv.currency == currency and self == PLAIN else None
        if (self.gst and inv.tax is not None) or (self != PLAIN and inv.currency != "INR"):
            return None
        return inv.due_inr + inv.amount_inr * (self.gst - self.tds)


PLAIN = Terms()
TERMS = [
    Terms(Decimal(gst) / 100, Decimal(tds) / 100)
    for gst, tds in product(("0", "18", "12", "5", "28"), ("0", "2", "10", "0.1", "1", "5"))
]
NO_GST = [t for t in TERMS if not t.gst]
"""The terms for an invoice whose GST the register gives."""


@dataclass(frozen=True)
class Group:
    pass_name: str
    receipts: tuple[Receipt, ...]
    invoices: tuple[Invoice, ...]
    terms: Terms | None = PLAIN


def agreed(receipts: Iterable[Receipt], invoices: tuple[Invoice, ...]) -> Terms | None:
    """The first of `TERMS` under which the receipts are what the invoices bring; None if none."""
    receipts = tuple(receipts)
    paid, currency = sum(r.amount for r in receipts), receipts[0].currency
    return next((t for t in TERMS if agrees(t, paid, currency, invoices)), None)


def agrees(terms: Terms, paid: Decimal | int, currency: str, invoices: tuple[Invoice, ...]) -> bool:
    owed = [terms.owed(i, currency) for i in invoices]
    known = [amount for amount in owed if amount is not None]
    slack = RUPEE * len(invoices) if currency == "INR" else 0
    return len(known) == len(owed) and abs(sum(known) - paid) <= slack


def comparable(receipts: tuple[Receipt, ...], invoices: tuple[Invoice, ...]) -> bool:
    """The receipts are in one currency and every invoice has an amount in it."""
    currencies = {r.currency for r in receipts}
    return len(currencies) == 1 and all(
        PLAIN.owed(i, r.currency) is not None for r in receipts[:1] for i in invoices
    )


def _is_word(text: str, at: int) -> bool:
    return 0 <= at < len(text) and text[at] in WORD


def tokens(text: str, lengths: set[int]) -> set[str]:
    """The parts of the text of these lengths with no letter or digit (A-Z, 0-9) next to them."""
    text = text.upper()
    starts = [i for i in range(len(text)) if not _is_word(text, i - 1)]
    ends = {i for i in range(1, len(text) + 1) if not _is_word(text, i)}
    return {text[i : i + n] for i in starts for n in lengths if i + n in ends}


def _names(r: Receipt, inv: Invoice) -> bool:
    """Whether the invoice's number in the receipt's text means the invoice: a number with no
    letter is any number, so the party or the amount has to agree too."""
    if not comparable((r,), (inv,)):
        return False
    if any(c.isalpha() for c in inv.number):
        return True
    return (r.party is not None and r.party == inv.party) or agreed([r], (inv,)) is not None


class _Pool:
    """The receipts and invoices not yet matched, and the groups taken so far."""

    def __init__(self, receipts: list[Receipt], invoices: list[Invoice], window: int) -> None:
        self.groups: list[Group] = []
        self.window = window
        self.receipts = {r.key: r for r in sorted(receipts, key=lambda r: (r.day, r.key))}
        self.invoices = {i.key: i for i in sorted(invoices, key=lambda i: (i.day, i.key))}
        self.named: dict[Key, set[Key]] = {}

    def take(self, group: Group) -> None:
        self.groups.append(group)
        for r in group.receipts:
            del self.receipts[r.key]
        for i in group.invoices:
            del self.invoices[i.key]

    def near(self, r: Receipt, inv: Invoice) -> bool:
        return inv.key in self.invoices and abs((r.day - inv.day).days) <= self.window

    def confirmed(self, matches: list[tuple[list[Key], list[Key]]]) -> None:
        """Take the confirmed matches; those that pay lines of one invoice are one group. A match
        is left out when a line is not free or is in an earlier one, or the currencies differ."""
        owner = {key: i for i in self.invoices.values() for key, _, _ in i.lines}
        used: set[Key] = set()
        joined: dict[Key, tuple[dict[Key, Receipt], dict[Key, Invoice]]] = {}
        for bank, lines in matches:
            paid = [cast(Key, tuple(k)) for k in bank]
            rows = [cast(Key, tuple(k)) for k in lines]
            if any(k not in self.receipts for k in paid) or any(k not in owner for k in rows):
                continue
            rs = {k: self.receipts[k] for k in paid}
            iv = {owner[k].key: owner[k] for k in rows}
            for other in [joined[k] for k in iv if k in joined]:
                rs, iv = other[0] | rs, other[1] | iv
            if used.isdisjoint(paid + rows) and comparable(tuple(rs.values()), tuple(iv.values())):
                used.update(paid + rows)
                joined |= dict.fromkeys(iv, (rs, iv))
        for rs, iv in {id(group): group for group in joined.values()}.values():
            receipts, invoices = tuple(rs.values()), tuple(iv.values())
            self.take(Group("confirmed", receipts, invoices, agreed(receipts, invoices)))

    def name(self) -> list[tuple[tuple[Receipt, ...], tuple[Invoice, ...]]]:
        """Which invoices each receipt names (`named`), and what names each other together."""
        numbers: dict[str, list[Invoice]] = defaultdict(list)
        for inv in self.invoices.values():
            numbers[inv.number.upper()].append(inv)
        lengths = {len(number) for number in numbers}
        clusters: dict[Key, tuple[set[Key], set[Key]]] = {}
        for r in self.receipts.values():
            for token in sorted(tokens(r.text, lengths) & numbers.keys()):
                found = [i for i in numbers[token] if _names(r, i)]
                if len(found) > 1:
                    found = [i for i in found if self.near(r, i)]
                if len(found) == 1:
                    self.named.setdefault(r.key, set()).add(found[0].key)
            joined: tuple[set[Key], set[Key]] = ({r.key}, set(self.named.get(r.key, ())))
            for key in list(joined[1]):
                if (other := clusters.get(key)) is not None:
                    joined = (joined[0] | other[0], joined[1] | other[1])
            clusters |= dict.fromkeys(joined[1], joined)
        unique = {id(c): c for c in clusters.values()}.values()
        return [
            (tuple(map(self.receipts.get, sorted(rs))), tuple(map(self.invoices.get, sorted(iv))))
            for rs, iv in unique
        ]  # type: ignore[misc]

    def singles(self) -> dict[str, list[Terms]]:
        """`party_amount_date`; returns the terms each party pays under (`USUAL`)."""
        index: dict[tuple[str, str, Terms, int], list[Invoice]] = defaultdict(list)
        for inv in self.invoices.values():
            apply = TERMS if inv.tax is None else NO_GST
            for terms, currency in product(apply, {"INR", inv.currency}):
                if inv.party and (owed := terms.owed(inv, currency)) is not None:
                    index[inv.party, currency, terms, int(owed)].append(inv)

        def fits(r: Receipt, terms: Terms) -> list[Invoice]:
            near = range(int(r.amount) - 1, int(r.amount) + 2)
            found = [i for x in near for i in index.get((r.party or "", r.currency, terms, x), ())]
            return [
                i for i in found
                if self.near(r, i) and i.day <= r.day
                and agrees(terms, r.amount, r.currency, (i,)) and self.holds(r, (i,))
            ]  # fmt: skip

        known = NO_GST if all(i.tax is not None for i in self.invoices.values()) else TERMS
        hits: dict[str, Counter[Terms]] = defaultdict(Counter)
        for r in self.receipts.values():
            if r.party:
                hits[r.party].update(terms for terms in known if fits(r, terms))
        usual = {
            party: [t for t, n in found.most_common() if n >= found.most_common(1)[0][1] * USUAL]
            for party, found in hits.items()
        }
        for r in list(self.receipts.values()):
            for terms in usual.get(r.party or "", ()):
                if found := fits(r, terms):
                    best = min(found, key=lambda i: (i.day, i.key))
                    self.take(Group("party_amount_date", (r,), (best,), terms))
                    break
        return usual

    def runs(self, usual: dict[str, list[Terms]]) -> None:
        """`party_oldest`: 2 to `RUN` open invoices of the party next to each other by date."""
        open_: dict[str | None, list[Invoice]] = defaultdict(list)
        for inv in self.invoices.values():
            open_[inv.party].append(inv)
        days = {party: [i.day for i in found] for party, found in open_.items()}
        due: dict[tuple[str, Terms], list[Decimal | None]] = {}
        for r in list(self.receipts.values()):
            named = [
                self.invoices[k].party for k in self.named.get(r.key, ()) if k in self.invoices
            ]
            party = r.party or next(iter(named), None)
            if party is None or r.currency != "INR":
                continue
            dated = days.get(party, [])
            first = bisect_left(dated, r.day - timedelta(days=self.window))
            last = bisect_right(dated, r.day)
            at = [n for n in range(first, last) if open_[party][n].key in self.invoices]
            mine = [open_[party][n] for n in at]
            taxed = all(i.tax is not None for i in mine)
            for terms in usual.get(party) or TERMS:
                if taxed and terms.gst:
                    continue
                if (owed := due.get((party, terms))) is None:
                    owed = due[party, terms] = [terms.owed(i, "INR") for i in open_[party]]
                found = [
                    x for x in _runs([owed[n] for n in at], r.amount, mine) if self.holds(r, x)
                ]
                if len(found) == 1:
                    self.take(Group("party_oldest", (r,), found[0], terms))
                    break

    def holds(self, r: Receipt, invoices: tuple[Invoice, ...]) -> bool:
        return self.named.get(r.key, set()) <= {i.key for i in invoices}


def _runs(
    owed: list[Decimal | None], paid: Decimal, invoices: list[Invoice]
) -> list[tuple[Invoice, ...]]:
    """The runs of two or more `invoices` whose `owed` amounts add up to what was paid."""
    found = []
    rising = all(amount is None or amount >= 0 for amount in owed)
    low, high = paid - RUPEE, paid + RUPEE
    for first in range(len(invoices)):
        total = Decimal(0)
        for last in range(first, min(first + RUN, len(invoices))):
            if (amount := owed[last]) is None:
                break
            total += amount
            if last > first and low <= total <= high:
                found.append(tuple(invoices[first : last + 1]))
            if rising and total > high:
                break
    return found


def match(
    receipts: list[Receipt],
    invoices: list[Invoice],
    window: int,
    confirmed: list[tuple[list[Key], list[Key]]] | None = None,
) -> list[Group]:
    """The matched groups, in pass order; the terms of a group are None when its amounts do not
    agree. `confirmed` are (bank keys, invoice line keys) the user confirmed."""
    pool = _Pool(receipts, invoices, window)
    pool.confirmed(confirmed or [])
    clusters = [(rs, iv) for rs, iv in pool.name() if comparable(rs, iv)]
    for rs, iv in clusters:
        if (terms := agreed(rs, iv)) is not None:
            pool.take(Group("reference", rs, iv, terms))
    pool.runs(pool.singles())
    for rs, iv in clusters:
        left_r = tuple(r for r in rs if r.key in pool.receipts)
        left_i = tuple(i for i in iv if i.key in pool.invoices)
        if left_r and left_i:
            pool.take(Group("reference", left_r, left_i, agreed(left_r, left_i)))
    return pool.groups

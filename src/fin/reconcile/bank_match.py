"""Bank receipts against sales invoices: the fixed matching passes (docs/product.md D5).

No fuzzy or ML matching. Receipts (bank credits) and invoices are matched in this order, and each
group records the pass that made it:

  confirmed          a match Claude proposed and the user confirmed (applied first);
  reference          the invoice number appears in the receipt's reference or remarks (whole
                     tokens): a receipt naming several invoices, or several receipts naming one,
                     form one group; the amounts need not agree (the difference is a line);
  party_amount_date  same customer, same amount, dates at most the window apart; the closest
                     dates go first, then the earlier invoice;
  amount_date        same amount, dates within the window, and neither the receipt nor the
                     invoice has another candidate (customers that are both known must agree).

Amounts are compared in the receipt's currency: an INR receipt with an invoice's Amount in Rs plus
its GST from the register's tax columns (owner decision 9, 2026-11-30; Amount in Rs alone when the
register has no GST for the line; no TDS allowance) (a foreign-currency invoice too), a
foreign-currency receipt with the Amount of an invoice in that same
currency only. Receipts in different currencies never form one group. What is left over is
unmatched: it goes to Claude.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import cast

Key = tuple[int, str, int]
WORD = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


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
    key: Key
    day: date
    currency: str
    amount: Decimal
    amount_inr: Decimal
    party: str | None
    number: str
    tax: Decimal | None = None

    @property
    def due_inr(self) -> Decimal:
        """What the customer pays in rupees: Amount in Rs plus its GST (Amount in Rs alone when the
        register has no GST for the line: `tax` None)."""
        return self.amount_inr + (self.tax or 0)


@dataclass(frozen=True)
class Group:
    pass_name: str
    receipts: tuple[Receipt, ...]
    invoices: tuple[Invoice, ...]


def _is_word(text: str, at: int) -> bool:
    return 0 <= at < len(text) and text[at] in WORD


def _named(text: str, numbers: dict[str, Invoice], lengths: set[int]) -> list[Invoice]:
    """The invoices whose number (upper case) is in the text as whole tokens: with no letter or
    digit (A-Z, 0-9) just before or after it."""
    text = text.upper()
    starts = [i for i in range(len(text)) if not _is_word(text, i - 1)]
    ends = {i for i in range(1, len(text) + 1) if not _is_word(text, i)}
    found = {text[i : i + n] for i in starts for n in lengths if i + n in ends}
    return [numbers[token] for token in found if token in numbers]


def _find(parent: dict[Key, Key], k: Key) -> Key:
    while parent[k] != k:
        parent[k] = parent[parent[k]]
        k = parent[k]
    return k


def _clusters(receipts: list[Receipt], unique: list[Invoice]) -> dict[Key, list[Key]]:
    """Receipts and invoices joined when the receipt names the invoice, as {root: [keys]}."""
    parent: dict[Key, Key] = {}
    used: set[Key] = set()
    numbers = {inv.number.upper(): inv for inv in unique}
    lengths = {len(number) for number in numbers}
    for r in receipts:
        for inv in _named(r.text, numbers, lengths):
            for k in (r.key, inv.key):
                parent.setdefault(k, k)
            parent[_find(parent, r.key)] = _find(parent, inv.key)
            used |= {r.key, inv.key}
    clusters: dict[Key, list[Key]] = {}
    for k in sorted(used):
        clusters.setdefault(_find(parent, k), []).append(k)
    return clusters


def _reference_groups(receipts: list[Receipt], invoices: list[Invoice]) -> list[Group]:
    count: dict[str, int] = {}
    for inv in invoices:
        count[inv.number.upper()] = count.get(inv.number.upper(), 0) + 1
    unique = [inv for inv in invoices if count[inv.number.upper()] == 1]
    r_by = {r.key: r for r in receipts}
    i_by = {i.key: i for i in unique}
    groups = []
    for keys in _clusters(receipts, unique).values():
        rs = tuple(r_by[k] for k in keys if k in r_by)
        iv = tuple(i_by[k] for k in keys if k in i_by)
        if comparable(rs, iv):
            groups.append(Group("reference", rs, iv))
    return groups


def in_currency(invoice: Invoice, currency: str) -> Decimal | None:
    """The invoice's amount in a receipt's currency: its Amount in Rs plus its GST (`due_inr`) for
    an INR receipt, its own Amount for a receipt in its currency, None for any other currency."""
    if currency == "INR":
        return invoice.due_inr
    return invoice.amount if invoice.currency == currency else None


def comparable(receipts: tuple[Receipt, ...], invoices: tuple[Invoice, ...]) -> bool:
    """The receipts (or, with none, the invoices) are in one currency and every invoice has an
    amount in it."""
    currencies = {r.currency for r in receipts} or {i.currency for i in invoices}
    if len(currencies) != 1:
        return False
    currency = currencies.pop()
    return all(in_currency(i, currency) is not None for i in invoices)


def _pairable(r: Receipt, inv: Invoice, window: int, need_party: bool) -> bool:
    """Whether a receipt and an invoice of the same amount are near enough in date and party."""
    if abs((r.day - inv.day).days) > window:
        return False
    if need_party:
        return r.party is not None and r.party == inv.party
    return not (r.party and inv.party and r.party != inv.party)


def _pairs(
    receipts: list[Receipt], invoices: list[Invoice], window: int, need_party: bool
) -> list[tuple[Receipt, Invoice]]:
    by_amount: dict[tuple[str, Decimal], list[Invoice]] = {}
    for inv in invoices:
        for currency in {"INR", inv.currency}:
            if (amount := in_currency(inv, currency)) is not None:
                by_amount.setdefault((currency, amount), []).append(inv)
    return [
        (r, inv)
        for r in receipts
        for inv in by_amount.get((r.currency, r.amount), [])
        if _pairable(r, inv, window, need_party)
    ]


class _Pool:
    """The receipts and invoices not yet matched, and the groups taken so far."""

    def __init__(self, receipts: list[Receipt], invoices: list[Invoice]) -> None:
        self.groups: list[Group] = []
        self.free_r = {r.key: r for r in receipts}
        self.free_i = {i.key: i for i in invoices}

    def take(self, group: Group) -> None:
        self.groups.append(group)
        for r in group.receipts:
            self.free_r.pop(r.key, None)
        for i in group.invoices:
            self.free_i.pop(i.key, None)

    def free(self) -> tuple[list[Receipt], list[Invoice]]:
        return list(self.free_r.values()), list(self.free_i.values())

    def confirmed(self, raw_bank: list[Key], raw_invoices: list[Key]) -> Group | None:
        """The confirmed group, or None when a line is no longer free or currencies differ."""
        bank_keys = list(dict.fromkeys(cast(Key, tuple(k)) for k in raw_bank))
        invoice_keys = list(dict.fromkeys(cast(Key, tuple(k)) for k in raw_invoices))
        if not all(k in self.free_r for k in bank_keys):
            return None
        if not all(k in self.free_i for k in invoice_keys):
            return None
        rs = tuple(self.free_r[k] for k in bank_keys)
        iv = tuple(self.free_i[k] for k in invoice_keys)
        if not comparable(rs, iv):
            return None
        return Group("confirmed", rs, iv)


def match(
    receipts: list[Receipt],
    invoices: list[Invoice],
    window: int,
    confirmed: list[tuple[list[Key], list[Key]]] | None = None,
) -> list[Group]:
    """The matched groups, in pass order. `confirmed` are (bank keys, invoice keys) the user
    confirmed; one whose lines are no longer all free is skipped."""
    pool = _Pool(receipts, invoices)
    for raw_bank, raw_invoices in confirmed or []:
        group = pool.confirmed(raw_bank, raw_invoices)
        if group is not None:
            pool.take(group)
    for group in _reference_groups(*pool.free()):
        pool.take(group)
    pairs = _pairs(*pool.free(), window, True)
    pairs.sort(
        key=lambda p: (abs((p[0].day - p[1].day).days), p[1].day, p[1].number, p[0].day, p[0].key)
    )
    for r, inv in pairs:
        if r.key in pool.free_r and inv.key in pool.free_i:
            pool.take(Group("party_amount_date", (r,), (inv,)))
    pairs = _pairs(*pool.free(), window, False)
    by_r: dict[Key, int] = {}
    by_i: dict[Key, int] = {}
    for r, inv in pairs:
        by_r[r.key] = by_r.get(r.key, 0) + 1
        by_i[inv.key] = by_i.get(inv.key, 0) + 1
    for r, inv in pairs:
        if by_r[r.key] == 1 and by_i[inv.key] == 1:
            pool.take(Group("amount_date", (r,), (inv,)))
    return pool.groups

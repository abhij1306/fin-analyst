"""bank_vs_invoices: the lines of the bank receipts <-> sales invoices reconciliation (D5).

`load` reads the engagement's loaded bank statements (credits are receipts), sales register lines
and Ledger Vouchers receipts (a receipt's party: the first register customer or vendor its
reference or remarks name; a Ledger Vouchers receipt's: its ledger, both matched to the register's
token by name, `fin.diligence.mask.Parties`); `build` matches them (`fin.reconcile.bank_match`) and
returns each period's lines (`fin.reconcile.base` lines, with `match_lines`: the `recon_match_lines`
rows):

- a matched group is `matched` (both sides equal in the receipt's currency) or `difference`; in
  rupees an invoice counts at Amount in Rs plus its GST (`Invoice.due_inr`, owner decision 9,
  2026-11-30), and a line with an invoice the register gives no GST for says it was compared before
  GST (`before_gst`). The invoice's match line keeps Amount in Rs (before GST): the
  `customer_collections` view reports invoiced, received and open amounts before GST;
- a rupee group whose invoices the register gives no GST for, with receipts 18% above their
  Amount in Rs (to a rupee per invoice), is a `gst` line: listed, not queried;
- a foreign-currency group whose amounts agree is compared in rupees: the receipt's booked value
  (the Ledger Vouchers receipt on the customer's ledger within the playbook rule `fx_window_days`
  of the bank date whose rate is within the rule `fx_rate_band` of the invoice's, named with its
  source in the line's note; further off it is another receipt)
  against the invoice's Amount in Rs. A difference is an `fx` line (gain positive, loss negative),
  never plugged; no booked receipt found is the note `no_booked_value`;
- a rupee receipt of invoices in one foreign currency (paid into a rupee account) whose rupees are
  within the rule `fx_rate_band` of the invoices' Amount in Rs is `matched` in that currency (paid
  in full) with an `fx` line for the rupee difference: the invoice's currency decides it, not the
  bank's;
- an unmatched receipt is `left_only`, an unmatched invoice `right_only` at what the customer owes
  (with its GST; the note "not yet due" when it is not past its due days at the period's last day).

A receipt counts in the period of its date (`period_of`: a statement across a year end splits; a
receipt outside the engagement is in no period); an invoice in the period of its date, for periods
that have a bank statement; a matched group in its receipts' period.
"""

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin.diligence.mask import Parties
from fin.periods import stored
from fin.playbook import values
from fin.playbook.resolve import Resolved
from fin.reconcile.bank_match import Group, Invoice, Key, Receipt, in_currency, match
from fin.reconcile.base import QUERIED_KINDS, SHOWN_ROWS, ZERO

CENT = Decimal("0.01")
GST_NOTE = "compared before GST"
GST_RATE = Decimal("0.18")


@dataclass(frozen=True)
class Booked:
    key: Key
    day: date
    party: str
    credit: Decimal


@dataclass
class Data:
    receipts: list[Receipt]
    invoices: list[Invoice]
    booked: list[Booked]
    periods: dict[str, tuple[date, date]]
    receipt_period: dict[Key, str]
    names: dict[int, str]
    confirmed: list[tuple[list[Key], list[Key]]]
    band: Resolved
    window: int
    fx_window: int
    due: int
    threshold: Decimal

    @property
    def rate_band(self) -> Decimal:
        return cast(Decimal, self.band.value)

    @property
    def band_text(self) -> str:
        return f"{self.rate_band:.0%} (fx_rate_band, {self.band.source})"


def period_bounds(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]
) -> dict[str, tuple[date, date]]:
    """The first and last day of each engagement period (`fiscal_periods`), and of the stub."""
    years = stored(con)
    out = {p: (years[p].start, years[p].end) for p in engagement["periods"].split(",")}
    if engagement.get("stub"):
        out[engagement["stub"]] = (engagement["stub_start"], engagement["stub_end"])
    return out


def period_of(day: date, bounds: dict[str, tuple[date, date]], stub: str | None) -> str | None:
    """The engagement period a bank line's date is in (`period_bounds`: the stub first, then the
    years of `fiscal_periods`), read when it is used so a redefined year moves no stored label;
    None outside the engagement (the line is in no period's matching)."""
    if stub and bounds[stub][0] <= day <= bounds[stub][1]:
        return stub
    return next((p for p, (a, b) in bounds.items() if p != stub and a <= day <= b), None)


def load(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any]) -> Data:
    eid = engagement["engagement_id"]
    bounds = period_bounds(con, engagement)
    parties = Parties(con)
    receipts, receipt_period = [], {}
    for fid, sheet, row, day, cur, ref, remarks, credit in con.execute(
        'SELECT b.file_id, b.sheet, b."row", b.txn_date, b.currency, b.reference, b.remarks, '
        "b.credit FROM bank_lines b JOIN source_files s ON s.file_id = b.file_id "
        "LEFT JOIN bank_statements st ON st.file_id = b.file_id WHERE s.status = 'loaded' "
        "AND (st.file_id IS NULL OR st.ties OR EXISTS (SELECT 1 FROM findings f WHERE "
        "f.file_id = b.file_id AND f.check_name = 'bank_tie' AND f.status = 'accepted')) "
        'AND s.engagement_id = ? AND b.credit > 0 ORDER BY b.file_id, b.sheet, b."row"',
        [eid],
    ).fetchall():
        period = period_of(day, bounds, engagement.get("stub"))
        if period is None:
            continue
        text = f"{ref or ''} {remarks or ''}"
        key = (fid, sheet, row)
        receipts.append(Receipt(key, day, cur, credit, parties.find(text), text))
        receipt_period[key] = period
    first = min(a for a, _ in bounds.values())
    last = max(b for _, b in bounds.values())
    invoices = []
    for fid, sheet, row, day, cur, amount, inr, party, number, tax in con.execute(
        "SELECT r.file_id, r.sheet, r.\"row\", r.invoice_date, coalesce(r.currency, 'INR'), "
        "r.amount, r.amount_inr, r.customer, r.invoice_no, "
        "CASE WHEN coalesce(r.igst, r.cgst, r.sgst, r.cess) IS NOT NULL THEN coalesce(r.igst, 0) "
        "+ coalesce(r.cgst, 0) + coalesce(r.sgst, 0) + coalesce(r.cess, 0) END "
        "FROM register_lines r JOIN source_files s "
        "USING (file_id) WHERE s.status = 'loaded' AND s.engagement_id = ? AND r.kind = 'sales' "
        'ORDER BY r.file_id, r.sheet, r."row"',
        [eid],
    ).fetchall():
        if cur == "INR" or amount is None:
            cur, own = "INR", inr
        else:
            own = Decimal(amount).quantize(CENT)
        if first <= day <= last:
            invoices.append(Invoice((fid, sheet, row), day, cur, own, inr, party, number, tax))
    booked = [
        Booked((fid, sheet, row), day, parties.party(ledger) or ledger, credit)
        for fid, sheet, row, day, ledger, credit in con.execute(
            'SELECT e.file_id, e.sheet, e."row", e.entry_date, e.ledger, e.credit '
            "FROM ledger_entries e "
            "JOIN source_files s USING (file_id) WHERE s.status = 'loaded' AND s.engagement_id = ? "
            "AND e.credit > 0 AND lower(coalesce(e.voucher_type, '')) LIKE '%receipt%' "
            'ORDER BY e.file_id, e.sheet, e."row"',
            [eid],
        ).fetchall()
    ]
    dated = con.execute(
        "SELECT DISTINCT b.txn_date FROM bank_lines b JOIN source_files s USING (file_id) "
        "WHERE s.status = 'loaded' AND s.engagement_id = ?",
        [eid],
    ).fetchall()
    statement_periods = {
        p for (day,) in dated if (p := period_of(day, bounds, engagement.get("stub"))) is not None
    }
    names = dict(
        con.execute(
            "SELECT file_id, file_name FROM source_files WHERE engagement_id = ?", [eid]
        ).fetchall()
    )
    confirmed = [
        ([tuple(k) for k in json.loads(b)], [tuple(k) for k in json.loads(i)])
        for b, i in con.execute(
            "SELECT bank_lines, invoice_lines FROM match_proposals WHERE engagement_id = ? "
            "AND status = 'confirmed' ORDER BY proposal_id",
            [eid],
        ).fetchall()
    ]
    return Data(
        receipts, invoices, booked,
        {p: bounds[p] for p in sorted(statement_periods) if p in bounds},
        receipt_period, names, confirmed, values.read(con, "fx_rate_band"),
        max(values.days(con, "match_window_days"), values.days(con, "invoice_due_days")),
        values.days(con, "fx_window_days"),
        values.days(con, "invoice_due_days"), values.query_threshold(con),
    )  # fmt: skip


def _text(data: Data, keys: list[Key]) -> str:
    keys = sorted(keys)
    shown = ", ".join(f"{data.names.get(f, f)} {s}!{r}" for f, s, r in keys[:SHOWN_ROWS])
    return shown + (f" and {len(keys) - SHOWN_ROWS} more" if len(keys) > SHOWN_ROWS else "")


def _period_of(day: date, periods: dict[str, tuple[date, date]]) -> str | None:
    return next((p for p, (a, b) in periods.items() if a <= day <= b), None)


class _Booking:
    """Ledger Vouchers receipts, each used once, for the rupee value of foreign receipts."""

    def __init__(self, booked: list[Booked], window: int, band: Decimal) -> None:
        self.free: dict[str | None, list[Booked]] = {}
        for b in booked:
            self.free.setdefault(b.party, []).append(b)
        self.window = window
        self.band = band

    def near(self, party: str | None, day: date) -> list[Booked]:
        return [b for b in self.free.get(party, []) if abs((b.day - day).days) <= self.window]

    def find(
        self, party: str | None, day: date, claim: bool, expected: Decimal | None = None
    ) -> Booked | None:
        """The nearest free receipt by date; with `expected` (rupees at the invoice's rate) only
        one within the rule fx_rate_band of it."""
        found = [
            b
            for b in self.near(party, day)
            if expected is None or abs(b.credit - expected) <= abs(expected) * self.band
        ]
        if not found:
            return None
        best = min(found, key=lambda b: (abs((b.day - day).days), b.key))
        if claim:
            self.free[party].remove(best)
        return best


def _line(
    level: str, key: str, kind: str, left: Decimal | None, right: Decimal | None, **more: Any
) -> dict[str, Any]:
    return {
        "kind": kind, "level": level, "key": key, "note": None, "account": None, "ledger": None,
        "left_amount": left, "right_amount": right,
        "difference": (left or ZERO) - (right or ZERO), "left_source": None, "right_source": None,
        "match_pass": None, "currency": None, "amount_inr": None, "match_lines": [], **more,
    }  # fmt: skip


def _mline(
    side: str, item: Receipt | Invoice, party: str | None, inr: Decimal | None
) -> dict[str, Any]:
    is_bank = side == "bank"
    return {
        "side": side, "key": item.key, "party": party, "day": item.day,
        "reference": item.text.strip()[:80] if isinstance(item, Receipt) else item.number,
        "currency": item.currency, "amount": item.amount,
        "amount_inr": inr if is_bank or isinstance(item, Receipt) else item.amount_inr,
    }  # fmt: skip


def before_gst(invoices: tuple[Invoice, ...] | list[Invoice]) -> str | None:
    """The note of an INR line with an invoice the register gives no GST for: it was compared
    before GST (owner decision 9, 2026-11-30); None when every invoice has its GST."""
    numbers = [i.number for i in invoices if i.tax is None]
    if not numbers:
        return None
    return (
        f"{GST_NOTE}: the register has no GST for {', '.join(numbers)}, so the receipt "
        "is compared with Amount in Rs alone"
    )


def _invoice_total(group: Group, currency: str) -> Decimal:
    """The group's invoices in the receipts' currency (`bank_match.comparable` made sure each has
    an amount in it)."""
    amounts = (in_currency(i, currency) for i in group.invoices)
    return sum((a for a in amounts if a is not None), ZERO)


def _group_lines(data: Data, group: Group, booking: _Booking) -> list[dict[str, Any]]:
    cur = group.receipts[0].currency if group.receipts else group.invoices[0].currency
    left = sum((r.amount for r in group.receipts), ZERO)
    right = _invoice_total(group, cur)
    diff = left - right
    inv_inr = sum((i.amount_inr for i in group.invoices), ZERO)
    party = next((i.party for i in group.invoices if i.party), None)
    amount_inr = diff if cur == "INR" or not right else (diff * inv_inr / right).quantize(CENT)
    mlines = [_mline("invoice", i, i.party, None) for i in group.invoices]
    booked_total, missing, vouchers, far = ZERO, False, [], []
    rate = inv_inr / right if right else None
    for r in group.receipts:
        value = _receipt_value(r, cur, diff, party, booking, rate, vouchers, far)
        missing = missing or value is None
        booked_total += value or ZERO
        mlines.append(_mline("bank", r, r.party or party, value))
    base = _line(
        "match", ", ".join(i.number for i in group.invoices),
        "matched" if diff == 0 else "difference", left, right, ledger=party,
        left_source=_text(data, [r.key for r in group.receipts]),
        right_source=_text(data, [i.key for i in group.invoices]), match_pass=group.pass_name,
        currency=cur, amount_inr=amount_inr, match_lines=mlines,
    )  # fmt: skip
    out = [base]
    if cur == "INR":
        base["note"] = before_gst(group.invoices)
        base |= _gst_class(group, diff)
        out += _rupee_account_fx(data, base, group, left, inv_inr)
    if cur != "INR" and diff == 0:
        out += _fx_lines(data, base, missing, booked_total, inv_inr, vouchers, far)
    return out


def _gst_class(group: Group, diff: Decimal) -> dict[str, Any]:
    """A rupee group whose invoices the register gives no GST for, and whose receipts exceed their
    Amount in Rs by 18% of it (to a rupee per invoice): a `gst` line, listed, not queried."""
    invoices = group.invoices
    if not invoices or any(i.currency != "INR" or i.tax is not None for i in invoices):
        return {}
    gst = sum((i.amount_inr for i in invoices), ZERO) * GST_RATE
    if diff == 0 or abs(diff - gst) > len(invoices):
        return {}
    numbers = ", ".join(i.number for i in invoices)
    return {
        "kind": "gst",
        "note": f"GST: the register has no GST for {numbers}, and the receipt is its Amount in Rs "
        "plus 18% (listed, not queried)",
    }


def _rupee_account_fx(
    data: Data, base: dict[str, Any], group: Group, received: Decimal, inv_inr: Decimal
) -> list[dict[str, Any]]:
    """A rupee receipt of invoices in one foreign currency, within the rule fx_rate_band of their
    Amount in Rs and not equal to it: the group line becomes `matched` in the invoices' currency
    (paid in full) and the rupee difference is an `fx` line (gain positive, loss negative); no
    line otherwise (further off it stays a `difference`)."""
    currencies = {i.currency for i in group.invoices}
    diff = received - inv_inr
    if "INR" in currencies or len(currencies) != 1 or diff == 0:
        return []
    if abs(diff) > abs(inv_inr) * data.rate_band:
        return []
    cur = currencies.pop()
    owed = sum((i.amount for i in group.invoices), ZERO)
    kind = "gain" if diff > 0 else "loss"
    base |= {
        "kind": "matched", "currency": cur, "left_amount": owed, "right_amount": owed,
        "difference": ZERO, "amount_inr": ZERO,
        "note": f"paid in full: {cur} invoices paid into a rupee account, the rupees received "
        f"within {data.band_text} of the invoices' rate",
    }  # fmt: skip
    return [
        base | {
            "kind": "fx", "currency": "INR", "left_amount": received, "right_amount": inv_inr,
            "difference": diff, "amount_inr": diff,
            "note": f"FX {kind}: rupees received less the invoices' Amount in Rs ({cur} invoices "
            "paid into a rupee account)",
        }
    ]  # fmt: skip


def _receipt_value(
    r: Receipt,
    cur: str,
    diff: Decimal,
    party: str | None,
    booking: _Booking,
    rate: Decimal | None,
    vouchers: list[Key],
    far: list[Key],
) -> Decimal | None:
    """A receipt's value in the group: rupees as is, a foreign one at its booked value (a voucher
    within the rule fx_rate_band of the invoice's `rate`; the voucher goes to `vouchers`, or the
    ones near it but further off to `far`)."""
    if cur == "INR":
        return r.amount
    if diff != 0:
        return None
    who = party or r.party
    hit = booking.find(who, r.day, True, r.amount * rate if rate is not None else None)
    if hit is None:
        far.extend(b.key for b in booking.near(who, r.day))
        return None
    vouchers.append(hit.key)
    return hit.credit


def _fx_lines(
    data: Data,
    base: dict[str, Any],
    missing: bool,
    booked_total: Decimal,
    inv_inr: Decimal,
    vouchers: list[Key],
    far: list[Key],
) -> list[dict[str, Any]]:
    """The fx line of an agreeing foreign group (none when it ties), naming the booked vouchers;
    a note when no booked value, naming the vouchers set aside as another receipt."""
    if missing:
        base["note"] = "no booked value: " + (
            "the Receipt vouchers near the bank date on the customer's ledger "
            f"({_text(data, far)}) book a rate more than {data.band_text} from the "
            "invoice's: another receipt"
            if far
            else "no Receipt voucher on the customer's ledger near the bank date"
        )
        return []
    if booked_total == inv_inr:
        return []
    kind = "gain" if booked_total > inv_inr else "loss"
    return [
        base | {
            "kind": "fx", "left_amount": booked_total, "right_amount": inv_inr,
            "difference": booked_total - inv_inr, "currency": "INR",
            "amount_inr": booked_total - inv_inr,
            "left_source": _text(data, vouchers),
            "note": f"FX {kind}: receipt as booked less the invoice's Amount in Rs (the booked "
            "receipt is the nearest Receipt voucher on the customer's ledger at a rate within "
            f"{data.band_text} of the invoice's: check it is this one)",
        }
    ]  # fmt: skip


def _rate(data: Data, cur: str, party: str | None, day: date) -> Decimal | None:
    """Rupees per unit of `cur` from the latest invoice of the party on or before the day."""
    rows = [
        i for i in data.invoices
        if i.currency == cur and i.amount and i.party == party and i.day <= day
    ]  # fmt: skip
    if not rows:
        return None
    last = max(rows, key=lambda i: (i.day, i.key))
    return last.amount_inr / last.amount


def _wants_query(line: dict[str, Any], threshold: Decimal) -> bool:
    """A difference, receipt or invoice line at or above the threshold in rupees (a foreign line
    with no rupee value too); not an invoice that is not yet due, never an fx line."""
    if line["kind"] not in QUERIED_KINDS or line.get("not_due"):
        return False
    return line["amount_inr"] is None or abs(line["amount_inr"]) >= threshold


def build(data: Data) -> dict[str, list[dict[str, Any]]]:
    """The lines of every period that has a bank statement: {period: [line, ...]}, each with
    `needs_query` set."""
    groups = match(data.receipts, data.invoices, data.window, data.confirmed)
    booking = _Booking(data.booked, data.fx_window, data.rate_band)
    out: dict[str, list[dict[str, Any]]] = {p: [] for p in data.periods}
    matched_r = {r.key for g in groups for r in g.receipts}
    matched_i = {i.key for g in groups for i in g.invoices}
    for group in groups:
        period = min(data.receipt_period[r.key] for r in group.receipts) if group.receipts else None
        if period in out:
            out[period] += _group_lines(data, group, booking)
    _add_receipts(out, data, booking, matched_r)
    _add_invoices(out, data, matched_i, data.due)
    for lines in out.values():
        for line in lines:
            line["needs_query"] = _wants_query(line, data.threshold)
    return out


def _unmatched_value(data: Data, r: Receipt, booking: _Booking) -> Decimal | None:
    """An unmatched receipt in rupees: as is, its booked value, or at the party's last rate."""
    if r.currency == "INR":
        return r.amount
    hit = booking.find(r.party, r.day, True)
    if hit:
        return hit.credit
    rate = _rate(data, r.currency, r.party, r.day)
    return (r.amount * rate).quantize(CENT) if rate else None


def _add_receipts(
    out: dict[str, list[dict[str, Any]]], data: Data, booking: _Booking, matched: set[Key]
) -> None:
    for r in data.receipts:
        period = data.receipt_period[r.key]
        if r.key in matched or period not in out:
            continue
        value = _unmatched_value(data, r, booking)
        out[period].append(
            _line("receipt", f"{r.key[0]}:{r.key[1]}!{r.key[2]} {r.day}", "left_only",
                  r.amount, None,
                  ledger=r.party, left_source=_text(data, [r.key]), currency=r.currency,
                  amount_inr=value, match_lines=[_mline("bank", r, r.party, value)])
        )  # fmt: skip


def _add_invoices(
    out: dict[str, list[dict[str, Any]]], data: Data, matched: set[Key], due: int
) -> None:
    for i in data.invoices:
        period = _period_of(i.day, data.periods)
        if i.key in matched or period is None:
            continue
        overdue = (data.periods[period][1] - i.day).days > due
        notes = [
            "" if overdue else "not yet due",
            (before_gst([i]) or "") if i.currency == "INR" else "",
        ]
        out[period].append(
            _line("invoice", i.number, "right_only", None, in_currency(i, i.currency),
                  ledger=i.party, right_source=_text(data, [i.key]), currency=i.currency,
                  amount_inr=-i.due_inr, note="; ".join(n for n in notes if n) or None,
                  not_due=not overdue, match_lines=[_mline("invoice", i, i.party, None)])
        )  # fmt: skip

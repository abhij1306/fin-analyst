"""sales_register_vs_gl and purchase_register_vs_gl (docs/product.md D4).

The register's invoice lines of the period (Amount in Rs, before GST; by invoice date, from every
loaded registers file) are compared with the Ledger Vouchers entries of the period on the ledgers
confirmed to the books account: revenue for sales (credit - debit), purchases of stock-in-trade
and cost of materials for purchases (debit - credit). Left is the register, right is the books;
difference = register - books. Three levels, in this order:

- month: register invoice month vs entry month; a roll-up, listed;
- party: register customer or vendor token vs the entry's particulars (the party ledger, by name:
  matched to the register's token through the masked names, `fin.diligence.mask.Parties`); a
  roll-up, listed;
- invoice: the line a query can be raised on, an invoice with its voucher, or one posting with the
  invoices it adds up (`postings.py` has the rules). An invoice only in the register is left_only,
  a voucher only in the books is right_only; when they are more than LINES, those below the query
  threshold are one `total` line, queried when either side's amounts, without their signs, reach it.

An invoice found on a ledger of another account (scrap in other income, job work in other expenses)
is compared there and counts on the books' side; one `account` line then gives the register against
the ledgers of the account alone.

A foreign-currency invoice on both sides whose amounts differ only by the ledger's conversion rate
(the books' rupees within the playbook rule `price_band` of the register's) is an fx line: the note
gives both rates, FX gain or loss and the rule with its source: within the band, not confirmed. It
is queried like a difference, never plugged. A larger difference stays a difference.
"""

from collections import Counter
from datetime import date
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.diligence.engagement import rupees
from fin.diligence.mask import Parties
from fin.playbook import values
from fin.playbook.resolve import Resolved
from fin.reconcile.base import (
    ZERO,
    Computed,
    confirmed_ledgers,
    count_text,
    kind_of,
    loaded_file,
    make_line,
    month_of,
    no_ledger,
    require_file,
    rows_text,
    unconfirmed_blocks,
)
from fin.reconcile.postings import Doc, Pair, Spec, pairs, vouchers

LINES = 200
SHOWN = 4
UNPAIRED = "not matched line by line"
SALES = Spec(
    "sales_register_vs_gl", "sales", "customer", ("revenue",), ("other_income",), True, "revenue"
)
PURCHASE = Spec(
    "purchase_register_vs_gl",
    "purchase",
    "vendor",
    ("purchases_stock_in_trade", "cost_of_materials"),
    ("other_expenses", "ppe_net", "intangible_assets", "capital_work_in_progress"),
    False,
    "purchases",
)


def _register(
    con: duckdb.DuckDBPyConnection, spec: Spec, engagement_id: int, start: date, end: date
) -> tuple[list[Any], int]:
    rows = con.execute(
        f'SELECT f.file_id, f.file_name, r.sheet, r."row", r.invoice_no, r.invoice_date, '
        f"r.{spec.party_column}, r.amount_inr, r.amount, r.currency, "
        "trim(r.purchase_id), trim(r.bill_id) "
        "FROM register_lines r JOIN source_files f USING (file_id) WHERE f.engagement_id = ? "
        "AND f.kind = 'registers' AND f.status = 'loaded' AND r.kind = ? "
        'AND r.invoice_date BETWEEN ? AND ? ORDER BY f.file_id, r.sheet, r."row"',
        [engagement_id, spec.kind, start, end],
    ).fetchall()
    return rows, min((row[0] for row in rows), default=0)


def applies(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, spec: Spec
) -> bool:
    """The period's Ledger Vouchers and registers covering it are loaded."""
    voucher = loaded_file(con, engagement["engagement_id"], "ledger_vouchers", period)
    return voucher is not None and bool(
        _register(con, spec, engagement["engagement_id"], voucher[2], voucher[3])[0]
    )


def _docs(register: list[Any], spec: Spec) -> list[Doc]:
    """Register invoices: lines with the same number (and, for purchases, the same vendor: vendors
    number their own invoices) added up. A number that two parties share is shown with the party."""
    docs: dict[tuple[str, str], Doc] = {}
    for line in register:
        file_name, sheet, row, number, day, party, amount_inr, amount, currency = line[1:10]
        number = str(number).strip()
        scope = party if spec.kind == "purchase" else ""
        doc = docs.setdefault((scope, number), Doc(number, party, day, number))
        doc.add(party, day, amount_inr, (file_name, sheet, row))
        doc.ids |= {value for value in line[10:] if value}
        if currency and currency.upper() != "INR" and amount is not None:
            doc.currency = currency
            doc.foreign = (doc.foreign or ZERO) + Decimal(amount)
    counts: dict[str, int] = {}
    for doc in docs.values():
        counts[doc.number] = counts.get(doc.number, 0) + 1
    for doc in docs.values():
        if counts[doc.number] > 1:
            doc.key = f"{doc.number} ({doc.party})"
    return list(docs.values())


def _fx(spec: Spec, register: Doc, books: Doc, band: Resolved) -> str | None:
    """The fx note when the two sides differ only by the conversion rate (within the rule
    price_band), else None."""
    if not register.foreign or not register.amount or books.amount == register.amount:
        return None
    ratio = books.amount / register.amount
    limit = cast(Decimal, band.value)
    if abs(ratio - 1) > limit or ratio < 0:
        return None
    gain = (books.amount > register.amount) == spec.credit_side
    return (
        f"{register.currency} {register.foreign:,.2f}: register rate "
        f"{register.amount / register.foreign:.4f}, ledger rate "
        f"{books.amount / register.foreign:.4f}; register {rupees(register.amount)}, books "
        f"{rupees(books.amount)}: FX {'gain' if gain else 'loss'} "
        f"{rupees(abs(books.amount - register.amount))} (within {limit:.0%}, not confirmed: "
        f"price_band, {band.source})"
    )


def _invoice_line(spec: Spec, pair: Pair, band: Resolved) -> dict[str, Any]:
    register, books, note = pair
    left, right = (register.amount if register else None), (books.amount if books else None)
    kind = kind_of(left, right)
    if register and books and kind == "difference" and (fx := _fx(spec, register, books, band)):
        kind, note = "fx", fx
    doc = register or books
    assert doc is not None
    line = make_line(
        "invoice",
        doc.key,
        left,
        right,
        rows_text(register.refs) if register else None,
        rows_text(books.refs) if books else None,
        kind=kind,
        note=note,
    )
    return line | {"party": doc.party, "line_date": doc.day}


def _rollup(
    level: str,
    left: dict[str, list[Any]],
    right: dict[str, list[Any]],
) -> list[dict[str, Any]]:
    lines = []
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key), right.get(key)
        lines.append(
            make_line(
                level,
                key,
                a[0] if a else None,
                b[0] if b else None,
                count_text(a[1]) if a else None,
                count_text(b[1]) if b else None,
            )
        )
    return lines


def _totals(items: list[tuple[str, Decimal, tuple[str, str]]]) -> dict[str, list[Any]]:
    """key -> [the amount, the lines counted per (file name, sheet)]."""
    out: dict[str, list[Any]] = {}
    for key, amount, source in items:
        total = out.setdefault(key, [ZERO, Counter()])
        total[0] += amount
        total[1][source] += 1
    return out


def _few(lines: list[dict[str, Any]], threshold: Decimal) -> list[dict[str, Any]]:
    """The invoice lines; when those on one side only are more than LINES, the ones below the
    threshold as one line, which needs a query when the amounts of a side, without their signs,
    add up to the threshold (its net difference would hide them)."""
    alone = [x for x in lines if x["kind"] in ("left_only", "right_only")]
    small = [x for x in alone if abs(x["difference"]) < threshold]
    if len(alone) <= LINES or not small:
        return lines
    sides, gross = {}, ZERO
    for side in ("left", "right"):
        mine = [x for x in small if x["kind"] == f"{side}_only"]
        gross = max(gross, sum((abs(x["difference"]) for x in mine), ZERO))
        total = sum((x[f"{side}_amount"] for x in mine), ZERO) if mine else None
        sides[side] = (len(mine), total, mine[0][f"{side}_source"] if mine else None)
    (left, a, source_a), (right, b, source_b) = sides["left"], sides["right"]
    note = (
        f"{left} invoices with no voucher and {right} vouchers with no invoice, each below the "
        "threshold, added up; the month and party lines show where"
    )
    kind = "difference" if left and right else None
    line = make_line("total", UNPAIRED, a, b, source_a, source_b, kind=kind, note=note)
    line["needs_query"] = gross >= threshold
    added = {id(x) for x in small}
    return [*(x for x in lines if id(x) not in added), line]


def _elsewhere(spec: Spec, register: list[Doc], books: list[Doc]) -> list[dict[str, Any]]:
    """The register against the ledgers of its account alone, naming the others it was found on."""
    found: Counter[str] = Counter()
    for doc in books:
        if doc.elsewhere:
            for ledger, amount, _ in doc.other:
                found[ledger] += amount  # type: ignore[assignment]
    if not found:
        return []
    total = sum((doc.amount for doc in register), ZERO)
    booked = sum((doc.amount for doc in books), ZERO) - sum(found.values(), ZERO)
    named = [f"{ledger} {rupees(Decimal(amount))}" for ledger, amount in found.most_common(SHOWN)]
    more = f" and {len(found) - SHOWN} more ledgers" if len(found) > SHOWN else ""
    note = f"the register also holds what is booked in {', '.join(named)}{more}"
    return [
        make_line("account", f"{spec.what} ledgers alone", total, booked, None, None, note=note)
    ]


def compute(
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    period: str,
    spec: Spec,
) -> Computed:
    """The reconciliation of the period. E840 when the Ledger Vouchers or registers are not loaded
    or no ledger is confirmed to the books account."""
    engagement_id = engagement["engagement_id"]
    voucher = require_file(
        con, company, engagement_id, "ledger_vouchers", period, "Ledger Vouchers"
    )
    rows, first_file = _register(con, spec, engagement_id, voucher[2], voucher[3])
    if not rows:
        raise ReconCannotRun(
            f"{company} {period}: no loaded {spec.kind} register has invoices dated "
            f"{voucher[2]} to {voucher[3]} (`fin ingest {company} <file> --kind registers`); "
            "nothing recorded"
        )
    if not confirmed_ledgers(con, spec.accounts):
        raise no_ledger(company, period, spec.accounts, spec.what)
    register, books = _docs(rows, spec), vouchers(con, voucher[:2], spec, Parties(con))
    band, window = values.read(con, "price_band"), values.days(con, "match_window_days")
    invoices = [_invoice_line(spec, pair, band) for pair in pairs(register, books, spec, window)]
    months, parties = (
        [_totals([(key(party, day), n, source)
                  for doc in docs for party, day, n, source in doc.parts])
         for docs in (register, books)]
        for key in (lambda _, day: month_of(day), lambda party, _: party or "")
    )  # fmt: skip
    rollups = [*_rollup("month", *months), *_rollup("party", *parties)]
    return Computed(
        [
            *_elsewhere(spec, register, books),
            *rollups,
            *_few(invoices, values.query_threshold(con)),
        ],
        first_file,
        voucher[0],
        unconfirmed_blocks(con, voucher[0]),
    )


def sales_register_vs_gl(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """Sales register vs the revenue ledgers' Ledger Vouchers entries, for the period."""
    return compute(con, company, engagement, period, SALES)


def purchase_register_vs_gl(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """Purchase register vs the purchase ledgers' Ledger Vouchers entries, for the period."""
    return compute(con, company, engagement, period, PURCHASE)

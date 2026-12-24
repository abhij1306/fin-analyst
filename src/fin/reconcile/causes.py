"""What in a register can explain an amount above the reported figure (`reported.py`): lines listed
under the comparison, never queried or taken out. Each is a fact of the register the user checks:

- sales: an invoice line of the same customer, product, quantity and amount again under another
  number within DAYS (an invoice cancelled and raised again, with both left in the export);
- purchases: bills of the year booked after it (purchase_cutoff queries them), and a vendor that is
  no ledger of the year's trial balance while most vendors are, or, when the ledgers cannot tell,
  whose lines have no GST (an internal cost allocation).

- sales, before those: ledgers of the year's trial balance on the other side of the line between
  revenue and other income (`apart`), when they alone make up the whole difference.

A cause larger than the difference is left out: a manufacturer that sells the same part to the same
customer every day repeats lines without billing twice.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from itertools import combinations
from math import comb
from typing import Any

import duckdb

from fin.db.rows import fetch_dicts
from fin.diligence.engagement import rupees
from fin.diligence.mask import Parties
from fin.reconcile.base import ZERO, make_line, rows_text

DAYS = 7
LEVEL = "cause"
YEAR = """
SELECT r.*, s.file_name FROM register_lines r JOIN source_files s USING (file_id)
WHERE s.engagement_id = ? AND s.status = 'loaded' AND r.kind = ? AND r.invoice_date BETWEEN ? AND ?
"""
REPEATED = f"""
WITH year AS ({YEAR})
SELECT l.invoice_no, l.invoice_date AS day, l.customer AS party, l.amount_inr, l.file_name,
    l.sheet, l."row", max_by(e.invoice_no, e.invoice_date) AS first_no
FROM year l JOIN year e ON e.customer = l.customer AND e.invoice_no <> l.invoice_no
    AND e.product IS NOT DISTINCT FROM l.product AND e.quantity IS NOT DISTINCT FROM l.quantity
    AND e.amount_inr = l.amount_inr AND l.invoice_date - e.invoice_date BETWEEN 0 AND {DAYS}
    AND (e.invoice_date, e.invoice_no) < (l.invoice_date, l.invoice_no)
WHERE l.amount_inr > 0
GROUP BY ALL ORDER BY day, l.invoice_no, l."row"
"""  # noqa: S608
PURCHASES = f"""
SELECT vendor AS party, amount_inr, file_name, sheet, "row", booked_on,
    register_gst(gst_total, igst, cgst, sgst, cess) AS gst
FROM ({YEAR}) ORDER BY file_id, sheet, "row"
"""  # noqa: S608
LEDGERS = """
SELECT DISTINCT t.ledger FROM trial_balance t JOIN source_files s USING (file_id)
WHERE s.engagement_id = ? AND s.status = 'loaded' AND t.period = ? AND t.row_type = 'ledger'
"""
APART, NEAR, SETS = 5, Decimal(1), 200_000
REVENUE_LEDGERS = """
SELECT t.ledger, a.account, sum(t.closing_credit - t.closing_debit) AS amount,
    any_value(s.file_name) AS file_name, any_value(t.sheet) AS sheet, min(t."row") AS "row"
FROM trial_balance t JOIN source_files s USING (file_id)
JOIN ledger_accounts a ON a.ledger = t.ledger AND a.status = 'confirmed'
WHERE s.engagement_id = ? AND s.status = 'loaded' AND t.period = ? AND t.row_type = 'ledger'
    AND a.account IN ('revenue', 'other_income')
GROUP BY ALL HAVING amount <> 0 ORDER BY t.ledger
"""
Rows = list[dict[str, Any]]


def lines(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    year: tuple[str, date, date],
    kind: str,
    difference: Decimal,
) -> Rows:
    """The lines (level `cause`) of the causes that fit in `difference` (register less reported)
    of the year (its period, first and last day)."""
    if difference <= 0:
        return []
    params = [engagement["engagement_id"], kind, *year[1:]]
    found = _sales(con, params) if kind == "sales" else _purchases(con, params, year[0], year[2])
    return [
        make_line(
            LEVEL, key, total, None,
            rows_text([(r["file_name"], r["sheet"], r["row"]) for r in rows]), None, note=note,
        )
        for key, rows, note in found
        if (total := sum((r["amount_inr"] for r in rows), ZERO)) and total <= difference
    ]  # fmt: skip


def apart(
    con: duckdb.DuckDBPyConnection, engagement_id: int, period: str, difference: Decimal
) -> Rows:
    """The ledgers that make up `difference` (sales register less reported revenue) within NEAR:
    other income the register holds (left) less revenue it does not (right), as `cause` lines. The
    fewest ledgers, at most APART and of at most SETS sets of that many; [] when none do or when
    two such sets do."""
    if abs(difference) <= NEAR:
        return []
    rows = fetch_dicts(con, REVENUE_LEDGERS, [engagement_id, period])
    signed = [(r, r["amount"] if r["account"] == "other_income" else -r["amount"]) for r in rows]
    for size in range(1, min(APART, len(signed)) + 1):
        if comb(len(signed), size) > SETS:
            break
        found = [
            chosen for chosen in combinations(signed, size)
            if abs(sum((n for _, n in chosen), ZERO) - difference) <= NEAR
        ]  # fmt: skip
        if found:
            return [_ledger_line(row) for row, _ in found[0]] if len(found) == 1 else []
    return []


def _ledger_line(row: dict[str, Any]) -> dict[str, Any]:
    source = rows_text([(row["file_name"], row["sheet"], row["row"])])
    if row["account"] == "other_income":
        key, sides = "in the register, not in revenue", (row["amount"], None, source, None)
    else:
        key, sides = "in revenue, not in the register", (None, row["amount"], None, source)
    return make_line(LEVEL, f"{key}: {row['ledger']}", *sides, account=row["account"])


def _sales(con: duckdb.DuckDBPyConnection, params: list[Any]) -> list[tuple[str, Rows, str]]:
    rows = fetch_dicts(con, REPEATED, params)
    named = dict.fromkeys(f"{r['invoice_no']} (as {r['first_no']})" for r in rows)
    return [
        (
            "billed twice?",
            rows,
            f"{len(named)} invoices repeat one of the same customer, product, quantity and amount "
            f"within {DAYS} days: {', '.join(named)}",
        )
    ]


def _purchases(
    con: duckdb.DuckDBPyConnection, params: list[Any], period: str, end: date
) -> list[tuple[str, Rows, str]]:
    rows = fetch_dicts(con, PURCHASES, params)
    late = [r for r in rows if r["booked_on"] is not None and r["booked_on"] > end]
    out = [
        ("booked after the year", late, f"{len(late)} lines billed in the year, booked after it")
    ]
    vendors: dict[str, Rows] = defaultdict(list)
    for row in rows:
        vendors[row["party"]].append(row)
    parties = Parties(con)
    ledgers = con.execute(LEDGERS, [params[0], period]).fetchall()
    booked = {parties.token(ledger) for (ledger,) in ledgers} & set(vendors)
    known = len(booked) * 2 >= len(vendors)
    for vendor, mine in vendors.items():
        charged = [r["gst"] for r in mine if r["gst"] is not None]
        free = len(charged) == len(mine) and not any(charged)
        if any(charged) or (vendor in booked if known else not free):
            continue
        why = [
            *(["no ledger of the trial balance"] if known else []),
            *(["no GST on any line"] if free else []),
        ]
        note = f"{len(mine)} lines of {vendor}: {', '.join(why)} (an internal allocation?)"
        out.append((f"not a supplier? {vendor}", mine, note))
    return out


def summary(found: Rows) -> str | None:
    """'may be: billed twice? ₹8,425,250.00; ...' for the comparison's note."""
    if not found:
        return None
    return "may be: " + "; ".join(f"{x['key']} {rupees(abs(x['difference']))}" for x in found)

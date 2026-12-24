"""What the rows of a sales and purchase registers workbook mean (docs/product.md D3).

The rows come from `fin.extract.registers.read_registers`. Three steps, called by
`fin.diligence.sources.ingest_source`:

1. `parse`: each row becomes an invoice line. A row with no invoice number, date, party or Amount
   in Rs that fin can read is left out, and any other cell fin cannot read is stored blank: each is
   a finding (`fin.unread`), never a refusal. Rows named in the profile's `skip` (totals) are not
   lines; the last one's amount is kept as its sheet's own total.
2. `file_period`: the register has no period header, so the file's period comes from its invoice
   dates: first to last date, the fiscal years they fall in, and basis 'unaudited' when any date is
   in the engagement's stub. Lines outside the engagement are loaded and counted in the summary.
3. `load`: the lines are stored in `register_lines` with sheet + row, customer and vendor names
   masked (`customer` and `vendor` kinds) and handler and submitted-by as `user` tokens: the
   fields the client starred (docs/decisions/README.md, "Masking"); the other columns as filed. An
   invoice number that is really repeated (`duplicate_findings`) is a finding, not a failure: every
   row stays. An invoice of several lines is not one.
4. `controls`: each sheet's total beside its own Total row, and a finding when the two differ, or
   when Amount x Currency Rate is not Amount in Rs (often a wrong column mapped to one of them).

Amount in Rs is stored as filed (before GST); fin does not recompute it from amount and rate. A
register read with a profile that maps the GST columns (`billing_registers_gst`) stores each sales
line's IGST, CGST, SGST and Cess in rupees; a blank cell, or no such column, is NULL (not known, not
zero). `booked_on` is the day a bill was booked (its voucher date), `received_on` the goods
receipt's, `dispatched_on` a sale's dispatch; `reference` is the invoice or sale the line names,
`gst_total` the GST of a register that prints one figure for it.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Any

import duckdb

from fin.audit.errors import SourcePeriodInvalid
from fin.audit.logger import Run
from fin.db.rows import insert_rows
from fin.diligence.engagement import period_on
from fin.diligence.loading import clean_text as _text
from fin.diligence.mask import Masker
from fin.extract.ledger import SheetRow, amount, number, parse_date
from fin.extract.profiles import Profile, norm
from fin.extract.registers import RegisterTable
from fin.findings import record
from fin.periods import Calendar
from fin.unread import Unreadable, cell, keep_out

CHECK = "register_duplicate_invoice"
CONTROL = "register_total"
LINE_IDS = ("bill_id", "purchase_id")
SHOWN = 5
MASKED = {"customer": "customer", "vendor": "vendor", "handler": "user", "submitted_by": "user"}
IDS = ("bill_id", "purchase_id", "customer_id", "vendor_id", "invoice_no", "currency")
DATES = (
    "contract_start", "contract_end", "service_start", "service_end", "booked_on",
    "dispatched_on", "received_on",
)  # fmt: skip
NUMBERS = ("quantity", "rate", "amount", "currency_rate")
TAXES = ("igst", "cgst", "sgst", "cess", "gst_total")
COLUMNS = (
    "bill_id, purchase_id, customer_id, customer, vendor_id, vendor, location, invoice_no, "
    "contract_start, contract_end, invoice_date, order_type, product, service_start, service_end, "
    "quantity, rate, amount, currency, currency_rate, amount_inr, service_type, handler, "
    "submitted_by, period, igst, cgst, sgst, cess, product_line, "
    "booked_on, dispatched_on, received_on, reference, category, gstin, gst_total"
)


@dataclass(frozen=True)
class Line:
    kind: str
    sheet: str
    row: int
    invoice_date: date
    amount_inr: Decimal
    values: dict[str, Any]


@dataclass(frozen=True)
class Register:
    """`totals`: (sales or purchase, sheet) -> the amount of the sheet's own (last) Total row."""

    lines: list[Line]
    totals: dict[tuple[str, str], Decimal]


def _is_skipped(r: SheetRow, profile: Profile) -> bool:
    """A total row: no invoice date, and a cell named in the profile's `skip`. A dated row is
    always an invoice line, even when a product or party is called "Total"."""
    when = r.cells.get("invoice_date")
    if _text(when) is not None and norm(when) not in profile.skip:
        return False
    return r.is_named(profile.skip) or any(
        norm(v) in profile.skip for v in r.cells.values() if v is not None
    )


def _number(field: str, value: Any, profile: Profile, where: str) -> Any:
    """A number cell as filed (a GST cell in rupees, with the profile's unit); None when blank."""
    if _text(value) is None:
        return None
    return amount(value, profile, where) if field in TAXES else number(value, where)


def _field_values(cells: dict[str, Any], profile: Profile, where: str) -> dict[str, Any]:
    """The cells other than the invoice date and amount, as typed values; a date or number that
    does not parse is blank (noted)."""
    values: dict[str, Any] = {}
    for field, value in cells.items():
        at = f"{where} {field.replace('_', ' ')}"
        if field in DATES:
            values[field] = cell(partial(_date, value, profile, at), at, value)
        elif field in NUMBERS or field in TAXES:
            values[field] = cell(partial(_number, field, value, profile, at), at, value)
        elif field not in ("invoice_date", "amount_inr"):
            values[field] = _text(value)
    return values


def _date(value: Any, profile: Profile, where: str) -> date | None:
    """A date cell; None when blank. Unreadable when it is not in the profile's date format."""
    found = parse_date(value, profile, where)
    if found is None and _text(value) is not None:
        raise Unreadable(
            f"{where}: {value!r} is not a date in the profile's date format ({profile.formats}, "
            f"profile {profile.name})"
        )
    return found


def _line(kind: str, r: SheetRow, profile: Profile, file_name: str) -> Line:
    """The invoice line of a row. Unreadable when it has no invoice number, party, invoice date
    or Amount in Rs fin can read."""
    where = f"{file_name} {r.sheet}!{r.row}"
    cells = r.cells
    party = "customer" if kind == "sales" else "vendor"
    for field in ("invoice_no", party, "invoice_date", "amount_inr"):
        if _text(cells.get(field)) is None:
            name = "Amount in Rs" if field == "amount_inr" else field.replace("_", " ")
            raise Unreadable(f"{where}: no {name} on this {kind} register row")
    invoice_date = _date(cells.get("invoice_date"), profile, f"{where} invoice date")
    if invoice_date is None:
        raise Unreadable(f"{where}: no invoice date on this {kind} register row")
    amount_inr = amount(cells["amount_inr"], profile, where)
    return Line(
        kind, r.sheet, r.row, invoice_date, amount_inr, _field_values(cells, profile, where)
    )


def parse(table: RegisterTable, file_name: str) -> Register:
    """The invoice lines, sales sheets first, in row order, and the sheets' totals; a row that is
    not a line is left out (noted)."""
    lines: list[Line] = []
    totals: dict[tuple[str, str], Decimal] = {}
    for kind, rows in table.rows.items():
        for r in rows:
            with keep_out(r.sheet, r.row, r.cells):
                if not _is_skipped(r, table.profile):
                    lines.append(_line(kind, r, table.profile, file_name))
                elif _text(total := r.cells.get("amount_inr")) is not None:
                    where = f"{file_name} {r.sheet}!{r.row}"
                    totals[kind, r.sheet] = amount(total, table.profile, where)
    return Register(lines, totals)


def file_period(
    lines: list[Line], engagement: dict[str, Any], cal: Calendar
) -> tuple[str, str, date, date]:
    """(period name, basis, first invoice date, last invoice date) of the lines. E808 when there
    is none: a register has no period of its own."""
    if not lines:
        raise SourcePeriodInvalid(
            "no invoice line fin can read, so the register has no period (its invoice dates give "
            "it). Nothing loaded"
        )
    first = min(line.invoice_date for line in lines)
    last = max(line.invoice_date for line in lines)
    names = sorted({cal.fiscal_year(line.invoice_date) for line in lines})
    period = names[0] if len(names) == 1 else f"{names[0]}-{names[-1]}"
    stub = engagement.get("stub")
    in_stub = bool(stub) and any(
        period_on(line.invoice_date, engagement, cal) == stub for line in lines
    )
    return period, "unaudited" if in_stub else "audited", first, last


def _repeated(lines: list[tuple[Line, str]]) -> list[Line]:
    """The lines of one invoice number that repeat it: another party or invoice date than its
    first line's, or a line filed before in every column (its Bill or Purchase Id aside)."""
    first, party = lines[0]
    seen: set[str] = set()
    out = []
    for line, its_party in lines:
        filed = {k: v for k, v in line.values.items() if k not in LINE_IDS and v is not None}
        text = repr((line.amount_inr, sorted(filed.items())))
        if (its_party, line.invoice_date) != (party, first.invoice_date) or text in seen:
            out.append(line)
        seen.add(text)
    return out


def duplicate_findings(
    lines: list[Line],
    keys: list[str],
    file_name: str,
    engagement: dict[str, Any],
    cal: Calendar,
) -> list[dict[str, Any]]:
    """A finding per invoice number used again (`_repeated`): sales by invoice number, purchases by
    vendor and invoice number (vendors number their own invoices), both within a fiscal year (GST
    numbers start again each year). `keys`: each line's party as stored (token). The finding's
    figure is the repeated lines' Amount in Rs (what is at stake)."""
    invoices: dict[tuple[str, ...], list[tuple[Line, str]]] = {}
    for line, party in zip(lines, keys, strict=True):
        vendor, number_ = party if line.kind == "purchase" else "", norm(line.values["invoice_no"])
        key = (line.kind, vendor, number_, cal.fiscal_year(line.invoice_date))
        invoices.setdefault(key, []).append((line, party))
    out = []
    for (kind, vendor, _, _), group in invoices.items():
        again = _repeated(group) if len(group) > 1 else []
        if not again:
            continue
        (was, _), at_stake = group[0], sum((x.amount_inr for x in again), Decimal("0.00"))
        invoice_no, where = was.values["invoice_no"], f"{again[0].sheet}!{again[0].row}"
        named = ", ".join(f"{x.sheet}!{x.row}" for x in again[:SHOWN])
        more = f" and {len(again) - SHOWN} more rows" if len(again) > SHOWN else ""
        out.append(
            {
                "file_name": file_name,
                "check_name": CHECK,
                "finding": "duplicate_invoice_no",
                "statement": f"{kind}_register",
                "period": period_on(again[0].invoice_date, engagement, cal),
                "label": f"{vendor} {invoice_no} ({where})".strip(),
                "fin_value": at_stake,
                "difference": at_stake,
                "fin_source": where,
                "other_value": was.amount_inr,
                "other_source": f"{was.sheet}!{was.row}",
                "message": (
                    f"{kind} register: invoice number {invoice_no!r} is on "
                    f"{was.sheet}!{was.row} and again on {named}{more} (the same line twice, or "
                    "another party or date); every row kept as filed"
                ),
            }
        )
    return out


TOTALS = """
SELECT kind, sheet, sum(amount_inr), count(*)
FROM register_lines WHERE file_id = ? GROUP BY kind, sheet ORDER BY kind DESC, min(rowid)
"""
YEARS = """
SELECT kind, coalesce(period, 'outside the engagement'), sum(amount_inr)
FROM register_lines WHERE file_id = ? GROUP BY ALL ORDER BY 1 DESC, 2
"""
CONVERTED = """
WITH lines AS (
    SELECT rowid AS line_no, sheet || '!' || "row" AS source, amount_inr, currency_rate
        * coalesce(amount, CASE WHEN currency_rate <> 1 THEN quantity * rate END) AS converted
    FROM register_lines WHERE file_id = ?
)
SELECT count(*), sum(converted), sum(amount_inr), arg_min(source, line_no) FROM lines
WHERE abs(abs(converted) - abs(amount_inr)) > greatest(1, abs(amount_inr) * 0.01)
"""


def controls(
    con: duckdb.DuckDBPyConnection, register: Register, file: dict[str, Any]
) -> tuple[list[str], list[dict[str, Any]]]:
    """(the totals to show, the findings) of the loaded lines: see the module docstring, step 4."""
    lines, found = [], []
    base = {"file_name": file["file_name"], "check_name": CONTROL, "period": file["period"]}
    for kind, sheet, total, count in con.execute(TOTALS, [file["file_id"]]).fetchall():
        own = register.totals.get((kind, sheet))
        line = f"{kind} sheet {sheet!r}: {count} lines, Rs {total:,.2f}"
        if own is None:
            lines.append(f"{line} (no Total row to compare with)")
            continue
        lines.append(f"{line}; its Total row: Rs {own:,.2f}")
        if own != total:
            found.append(
                base
                | {
                    "finding": "total_differs",
                    "statement": f"{kind}_register",
                    "label": f"{kind} total, sheet {sheet}",
                    "fin_value": total,
                    "other_value": own,
                    "difference": total - own,
                    "message": (
                        f"{kind} register sheet {sheet!r}: its {count} lines add up to Rs "
                        f"{total:,.2f}, its own Total row says Rs {own:,.2f}; rows kept as filed"
                    ),
                }
            )
    years = con.execute(YEARS, [file["file_id"]]).fetchall()
    for kind in dict.fromkeys(row[0] for row in years):
        shown = ", ".join(f"{period} Rs {total:,.2f}" for k, period, total in years if k == kind)
        lines.append(f"{kind} by invoice date: {shown}")
    row = con.execute(CONVERTED, [file["file_id"]]).fetchone()
    if row is not None and row[0]:
        count, converted, in_rupees, place = row
        found.append(
            base
            | {
                "finding": "converted_amount_differs",
                "statement": "registers",
                "label": "Amount x Currency Rate",
                "fin_value": in_rupees,
                "other_value": converted,
                "difference": in_rupees - converted,
                "fin_source": place,
                "message": (
                    f"registers: on {count} lines (the first {place}) Amount in Rs is not Amount x "
                    "Currency Rate; check that the profile maps the right columns. Rows kept as "
                    "filed"
                ),
            }
        )
    return lines, found


def load(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    register: Register,
    file: dict[str, Any],
    masker: Masker,
    engagement: dict[str, Any],
    cal: Calendar,
) -> list[str]:
    """Insert the lines (names masked) and record the duplicate-invoice and control-total
    findings; the lines to show."""
    lines = register.lines
    values = [dict(line.values) for line in lines]
    rows, parties = [], []
    for line, v in zip(lines, values, strict=True):
        for field, kind in MASKED.items():
            if v.get(field) is not None:
                v[field] = masker.token(kind, v[field])
        parties.append(v.get("customer") or v.get("vendor") or "")
        v["invoice_date"], v["amount_inr"] = line.invoice_date, line.amount_inr
        v["period"] = period_on(line.invoice_date, engagement, cal)
        rows.append(
            [file["file_id"], line.sheet, line.row, line.kind]
            + [v.get(field) for field in COLUMNS.split(", ")]
            + [run.run_id]
        )
    insert_rows(
        con,
        "register_lines",
        rows,
        f'file_id, sheet, "row", kind, {COLUMNS}, run_id',
    )
    name, file_id = file["file_name"], file["file_id"]
    findings = duplicate_findings(lines, parties, name, engagement, cal)
    record(
        run, company, con, findings, f"file_id = ? AND check_name = '{CHECK}'", [file_id], file_id
    )
    totals, off = controls(con, register, file)
    record(run, company, con, off, f"file_id = ? AND check_name = '{CONTROL}'", [file_id], file_id)
    count = {k: sum(1 for x in lines if x.kind == k) for k in ("sales", "purchase")}
    outside = sum(1 for x in lines if period_on(x.invoice_date, engagement, cal) is None)
    out = [
        f"registers {file['period']} ({file['period_start']} to {file['period_end']}): "
        f"{count['sales']} sales lines, {count['purchase']} purchase lines, "
        f"{masker.added} names newly masked, {len(findings) + len(off)} findings",
        *totals,
        *(f"finding: {f['message']}: `fin findings list {company}`" for f in off),
    ]
    if outside:
        out.append(
            f"{outside} lines have an invoice date outside the engagement's periods (loaded; "
            "filter on invoice_date)"
        )
    if findings:
        out.append(
            f"{len(findings)} invoice numbers are repeated (rows kept as filed; "
            f"findings, not failures): `fin findings list {company}`"
        )
    return out

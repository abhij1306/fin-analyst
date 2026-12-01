"""Synthetic tax readings and a later payroll snapshot (SPEC-22 items 14 and 15), under mock/extra/,
and their part of mock/EXPECTED.md. Every figure is derived from the books or the data definition.

- `form_26as_fy25.pdf` with Claude's reading `form_26as_fy25_reading.csv`: the TDS the domestic
  customers deducted (section 194J) at 2% of each quarter's FY25 invoices before GST;
- `tax_audit_report_fy25.pdf` with `tax_audit_report_fy25_reading.csv`: clause 23, the payment to
  the adviser (a related party) as the books have it, and clause 26, a provident fund payment made
  after its due date;
- `payroll_stub_sep.xlsx`: the employee master as on 30-Sep-2025 (the stub), with two leavers and
  one joiner, so attrition can be derived against the FY25 snapshot.
"""

import csv
import io
from collections.abc import Callable
from datetime import date

from mock.generator import books as b
from mock.generator import data as d
from mock.generator.sources import Sheet, at

AS_ON = date(2025, 9, 30)
LEAVERS = {"CA003": date(2025, 7, 31), "CA008": date(2025, 8, 15)}
JOINER = d.Employee(
    "CA010", "Tara Venkatesh", "Software Engineer", "Technology", "Products", "Platform",
    date(2025, 6, 1), 1500000,
)  # fmt: skip
TDS_RATE, TDS_SECTION = 2, "194J"
PF_LATE = 48000
NAMES = {
    "26as": "form_26as_fy25.pdf",
    "26as_reading": "form_26as_fy25_reading.csv",
    "audit": "tax_audit_report_fy25.pdf",
    "audit_reading": "tax_audit_report_fy25_reading.csv",
    "payroll": "payroll_stub_sep.xlsx",
}
COLUMNS = [
    "kind", "period", "counterparty", "nature", "amount", "section", "quarter", "audit_item",
    "books", "ledger", "page",
]  # fmt: skip


def _quarter(when: date) -> str:
    return f"Q{(when.month - 4) % 12 // 3 + 1}"


def credits(books: b.Books) -> list[tuple[str, str, int]]:
    """(deductor, quarter, TDS) for FY25, domestic customers only, in customer and quarter order."""
    out: dict[tuple[str, str], int] = {}
    for i in books.invoices:
        if i.kind == "sales" and i.currency == "INR" and b.period_of(i.when) == "FY25":
            key = (d.CUSTOMERS[i.party].ledger, _quarter(i.when))
            out[key] = out.get(key, 0) + i.amount_inr * TDS_RATE // 100
    return [(party, q, amount) for (party, q), amount in sorted(out.items())]


def consultancy(books: b.Books) -> int:
    start, end = d.PERIODS["FY25"]
    return sum(
        e[1]
        for v in books.vouchers
        if start <= v.when <= end
        for e in v.entries
        if e[0] == "Consultancy Fees"
    )


def _csv(rows: list[dict[str, str]]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows([{c: row.get(c, "") for c in COLUMNS} for row in rows])
    return buffer.getvalue()


def _audit_items(books: b.Books) -> list[dict[str, str]]:
    return [
        {"kind": "tax_audit_item", "period": "FY25", "counterparty": d.ADVISER_VENDOR,
         "nature": "Payment to a person specified under section 40A(2)(b)",
         "amount": str(consultancy(books)), "section": "Clause 23",
         "audit_item": "related_party_payment", "books": "debit", "ledger": "Consultancy Fees",
         "page": "2"},
        {"kind": "tax_audit_item", "period": "FY25", "nature": "Provident fund paid after the due "
         "date", "amount": str(PF_LATE), "section": "Clause 26", "audit_item": "statutory_due",
         "page": "3"},
    ]  # fmt: skip


def texts(books: b.Books) -> dict[str, str]:
    """mock/extra/ name -> the reading CSV."""
    tds = [
        {"kind": "tds_credit", "period": "FY25", "counterparty": party, "nature": "TDS deducted",
         "amount": str(amount), "section": TDS_SECTION, "quarter": q, "page": "1"}
        for party, q, amount in credits(books)
    ]  # fmt: skip
    return {NAMES["26as_reading"]: _csv(tds), NAMES["audit_reading"]: _csv(_audit_items(books))}


def pdfs(books: b.Books) -> dict[str, list[list[tuple[int, int, str]]]]:
    """mock/extra/ name -> the PDF's pages (x, y, text)."""
    tds = [(40, 40, f"Form 26AS (synthetic): annual tax statement of {d.COMPANY}, FY 2024-25")]
    tds.append((40, 70, "Part A: tax deducted at source. Deductor | Section | Quarter | TDS (Rs)"))
    for n, (party, q, amount) in enumerate(credits(books)):
        tds.append((40, 95 + 18 * n, f"{party} | {TDS_SECTION} | {q} | {amount:,}"))
    rows = _audit_items(books)
    audit = [
        [(40, 40, f"Form 3CD (synthetic): tax audit report of {d.COMPANY}, FY 2024-25")],
        [(40, 40, "Clause 23: payments to persons specified under section 40A(2)(b)"),
         (40, 70, f"{d.ADVISER_VENDOR} | Consultancy fees | Rs {int(rows[0]['amount']):,}")],
        [(40, 40, "Clause 26: sums referred to in section 43B"),
         (40, 70, f"Provident fund contribution paid after the due date | Rs {PF_LATE:,}")],
    ]  # fmt: skip
    return {NAMES["26as"]: [tds], NAMES["audit"]: audit}


def payroll() -> list[Sheet]:
    """The employee master as on 30-Sep-2025: the FY25 staff, two with resignation dates, and a
    joiner."""
    s = Sheet("Employee Master")
    s.add([d.COMPANY])
    s.add([f"Employee Master as on {AS_ON.day}-{AS_ON:%b-%Y} (Rs. in Rupees)"])
    s.add(
        ["Employee Code", "Employee Name", "Designation", "Department", "Vertical", "Sub Vertical",
         "Date of Joining", "Date of Resignation", "Gross Salary", "CTC"]
    )  # fmt: skip
    for e in [*d.EMPLOYEES, JOINER]:
        left = LEAVERS.get(e.code)
        s.add(
            [e.code, e.name, e.designation, e.department, e.vertical, e.sub_vertical, at(e.joined),
             at(left) if left else None, e.ctc * 9 // 10, e.ctc]
        )  # fmt: skip
    return [s]


def extra() -> dict[str, Callable[[], list[Sheet]]]:
    return {NAMES["payroll"]: payroll}


def section(books: b.Books) -> list[str]:
    """What `fin disclosures list`, `fin reconcile rpt_vs_books` and `fin payroll headcount`
    show for these files."""
    total = sum(amount for _, _, amount in credits(books))
    opening, closing = len(d.EMPLOYEES), len(d.EMPLOYEES) + 1 - len(LEAVERS)
    average = (opening + closing) / 2
    return [
        "## Tax readings and headcount (SPEC-22 items 14 and 15)",
        "",
        f"Load the readings with `fin disclosures load corvane extra/{NAMES['26as']} --reading "
        f"extra/{NAMES['26as_reading']}` (and the same for `{NAMES['audit']}`) once FY25 is "
        "loaded and the engagement is open.",
        "",
        f"- Form 26AS FY25: {len(credits(books))} credits, Rs {total:,} in total (2% of the "
        "domestic customers' invoices before GST, section 194J). The books have no ledger "
        "classed tds, so the comparison says no ledger confirmed as tds has a debit balance.",
        f"- Tax audit report FY25, clause 23: {d.ADVISER_VENDOR}, Rs {consultancy(books):,} "
        "against the Consultancy Fees debits: rpt_vs_books FY25 has one more line, ending "
        '"(tax audit report)", that ties.',
        f"- Clause 26: a provident fund payment of Rs {PF_LATE:,} made after the due date "
        "(statutory_due), listed in the schedule only.",
        f"- Headcount: FY25 as on 31-Mar-2025 has {opening} employees; attrition FY25 is not "
        "derivable (no leaver with a resignation date and no earlier snapshot). Load "
        f"`extra/{NAMES['payroll']}` with `--kind payroll` for the stub: as on 30-Sep-2025, "
        f"{closing} employees on roll, {len(LEAVERS)} leavers "
        f"({', '.join(sorted(LEAVERS))}), opening {opening} from the FY25 snapshot, average "
        f"headcount {average}, attrition {len(LEAVERS) / average:.6f}.",
        "",
    ]

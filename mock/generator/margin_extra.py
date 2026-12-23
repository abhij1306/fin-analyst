"""A synthetic registers workbook for purchase-to-sale matching (SPEC-22 item 5,
`mock/extra/registers_margin_cases.xlsx`) and its part of mock/EXPECTED.md.

It is `registers_revenue_cases.xlsx` (the data room's registers with the revenue cases of items 3
and 4) with resale lines carrying a Purchase Id and the purchases they resold, so it is held
until that workbook is removed: one purchase shared by two sales lines of two product lines, one
purchase on one line, and a resale line with no Purchase Id."""

from collections.abc import Callable
from datetime import date

from mock.generator import books as b
from mock.generator import data as d
from mock.generator import revenue_extra
from mock.generator.sources import PURCHASE_HEADERS, SALES_HEADERS, Sheet, at

NAME = "registers_margin_cases.xlsx"
DEVICE, KIT = "Edge gateway device", "Gateway installation kit"
CUSTOMER = (1112, "Kestrel Retail Pvt Ltd", "Bengaluru")
VENDOR = (2112, "Harrier Devices Pvt Ltd", "Pune")
SalesLine = tuple[str, date, int, int, str | None]
SALES: list[SalesLine] = [
    (DEVICE, date(2024, 7, 15), 4, 150000, "PM-001"),
    (KIT, date(2024, 7, 15), 1, 300000, "PM-001"),
    (DEVICE, date(2024, 11, 20), 1, 250000, "PM-002"),
    (DEVICE, date(2025, 2, 10), 1, 180000, None),
]
PURCHASES: list[tuple[str, str, date, int]] = [
    ("PM-001", DEVICE, date(2024, 7, 1), 400000),
    ("PM-001", KIT, date(2024, 7, 1), 300000),
    ("PM-002", DEVICE, date(2024, 11, 5), 200000),
]
CLASSES = {DEVICE: "hardware", KIT: "resale"}


def _without_total(sheet: Sheet) -> None:
    sheet.bold.discard(len(sheet.rows))
    sheet.rows.pop()


def sheet(books: b.Books) -> list[Sheet]:
    sales, purchase = revenue_extra.sheet(books)
    _without_total(sales)
    _without_total(purchase)
    party_id, name, place = CUSTOMER
    for n, (product, billed, qty, rate, purchase_id) in enumerate(SALES, 1):
        amount = qty * rate
        sales.add([f"M{n:04d}", purchase_id, party_id, name, place, f"MS-{n:03d}", None, None,
                   at(billed), "New", product, None, None, qty, rate, amount, "INR", 1.0, amount,
                   "Resale", d.HANDLERS[0], d.HANDLERS[1]])  # fmt: skip
    vendor_id, vendor, where = VENDOR
    for n, (purchase_id, product, billed, amount) in enumerate(PURCHASES, 1):
        purchase.add([purchase_id, vendor_id, vendor, where, f"HD-{n:03d}", at(billed), product, 1,
                      amount, amount, "INR", 1, amount, d.HANDLERS[0], d.HANDLERS[1]])  # fmt: skip
    sales.add(["Total", *([None] * (len(SALES_HEADERS) - 1))], bold=True)
    purchase.add(["Total", *([None] * (len(PURCHASE_HEADERS) - 1))], bold=True)
    return [sales, purchase]


def extra() -> dict[str, Callable[[], list[Sheet]]]:
    """mock/extra/ name -> the sheets."""
    return {NAME: lambda: sheet(b.build())}


def section() -> list[str]:
    """What the planted lines show once the workbook is loaded and the products classed."""
    shared = sum(amount for pid, _, _, amount in PURCHASES if pid == "PM-001")
    first, second = (qty * rate for _, _, qty, rate, pid in SALES if pid == "PM-001")
    device_share = round(shared * first / (first + second), 2)
    matched = sum(qty * rate for *_, qty, rate, pid in SALES if pid)
    cost = sum(amount for *_, amount in PURCHASES)
    unmatched = next(qty * rate for *_, qty, rate, pid in SALES if pid is None)
    return [
        "## Purchase-to-sale matching and named margins (SPEC-22 item 5)",
        "",
        f"`extra/{NAME}` is `extra/{revenue_extra.NAME}` with four resale lines to "
        f"{CUSTOMER[1]} (rows M0001 to M0004 of the Sales Register) and three purchase lines "
        f"from {VENDOR[1]} (Purchase Ids PM-001 and PM-002). Load it in place of the revenue "
        f"cases workbook (`fin ingest corvane extra/{NAME} --kind registers`, and `fin document "
        "delete-source` that workbook) and class the two products as below (Claude proposes, the "
        "user confirms):",
        "",
        "| Product | Class |",
        "|---|---|",
        *(f"| {product} | {klass} |" for product, klass in CLASSES.items()),
        "",
        "What `fin reconcile corvane sales_vs_purchases --period FY25` shows:",
        "",
        f"- PM-001 ({shared:,} over two purchase lines) is counted once and shared over the two "
        f"sales lines of two product lines by Amount in Rs: {device_share:,.2f} to the "
        f"{DEVICE} line ({first:,}) and {shared - device_share:,.2f} to the {KIT} line "
        f"({second:,}).",
        f"- Matched sales {matched:,}, their purchase cost {cost:,}, transaction margin "
        f"{matched - cost:,} (`margin_by`, `margin_bridge` step 1); coverage is matched sales "
        "over FY25 core sales.",
        f"- MS-004 ({DEVICE}, {unmatched:,}, no Purchase Id) is an invoice line resold with no "
        "purchase, at or above the threshold: it can be raised (`fin query raise --items`).",
        '- The other core lines have no Purchase Id: they show per class under "no purchase" '
        "(own services expect none; products with no class are not known).",
        "- These sales and purchase lines are not in the books: `sales_register_vs_gl` and "
        "`purchase_register_vs_gl` FY25 show them as register-only lines.",
        "",
    ]

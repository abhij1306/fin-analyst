"""A synthetic registers workbook with the revenue cases of SPEC-22 items 3 and 4
(`mock/extra/registers_revenue_cases.xlsx`) and its part of mock/EXPECTED.md.

It is the data room's registers workbook with planted sales lines before the Total row, so
loading it is held until the data room's is removed: a returning customer, a customer that drops
a product and buys less at a lower rate, a lost customer billed late, a three-year contract
billed up front and an incentive from the licence vendor booked as a sale."""

from collections.abc import Callable
from datetime import date

from mock.generator import books as b
from mock.generator import data as d
from mock.generator.sources import SALES_HEADERS, Sheet, at, registers

NAME = "registers_revenue_cases.xlsx"
LEARNING, ROUTE, ADDON = (
    "Learning analytics subscription",
    "Route analytics subscription",
    ("Route analytics add-on"),
)
MEDIA, INCENTIVE = "Media analytics licence (3 years)", "Partner incentive"
CLINIC = "Clinic analytics subscription"
PARTIES = {
    "C6": (1106, "Larkspur Learning Pvt Ltd", "Chennai"),
    "C7": (1107, "Tidewater Logistics Pvt Ltd", "Kochi"),
    "C9": (1109, "Marigold Diagnostics LLP", "Hyderabad"),
    "C10": (1110, "Sandpiper Media Pvt Ltd", "Mumbai"),
    "V": (1199, d.LICENCE_VENDOR, "Pune"),
}
Line = tuple[str, str, date, date, date, str, int, int, str]
LINES: list[Line] = [
    ("C6", LEARNING, date(2022, 6, 1), date(2022, 6, 1), date(2023, 5, 31), "New", 1, 400000,
     "Subscription"),
    ("C6", LEARNING, date(2024, 6, 1), date(2024, 6, 1), date(2025, 5, 31), "New", 1, 450000,
     "Subscription"),
    ("C7", ROUTE, date(2023, 4, 15), date(2023, 4, 1), date(2024, 3, 31), "Recurring", 12, 50000,
     "Subscription"),
    ("C7", ADDON, date(2023, 4, 15), date(2023, 4, 1), date(2023, 4, 30), "New", 1, 200000,
     "Services"),
    ("C7", ROUTE, date(2024, 4, 15), date(2024, 4, 1), date(2025, 3, 31), "Recurring", 10, 48000,
     "Subscription"),
    ("C9", CLINIC, date(2023, 8, 1), date(2023, 8, 1), date(2024, 7, 31), "New", 1, 300000,
     "Subscription"),
    ("C9", CLINIC, date(2025, 6, 20), date(2025, 1, 1), date(2025, 3, 31), "Recurring", 1, 75000,
     "Subscription"),
    ("C10", MEDIA, date(2023, 10, 1), date(2023, 10, 1), date(2026, 9, 30), "New", 1, 3600000,
     "Subscription"),
    ("V", INCENTIVE, date(2025, 1, 31), date(2025, 1, 1), date(2025, 1, 31), "Incentive", 1,
     250000, "Incentive"),
]  # fmt: skip
CLASSES = {
    "Fleet analytics subscription": ("own_service", "yes"),
    CLINIC: ("own_service", "yes"),
    "Hotel analytics subscription": ("own_service", "yes"),
    "Clinic analytics annual renewal": ("own_service", "yes"),
    "Analytics Platform": ("own_service", "yes"),
    "Analytics platform licence": ("own_service (or resale: the user decides)", "yes"),
    "Store analytics implementation": ("own_service", "no"),
    LEARNING: ("own_service", "yes"),
    ROUTE: ("own_service", "yes"),
    ADDON: ("one_time", "no"),
    MEDIA: ("own_service", "yes"),
    INCENTIVE: ("incentive", "no"),
}


def sheet(books: b.Books) -> list[Sheet]:
    sales, purchase = registers(books)
    sales.bold.discard(len(sales.rows))
    sales.rows.pop()
    for n, (party, product, billed, start, end, order, qty, rate, kind) in enumerate(LINES, 1):
        party_id, name, place = PARTIES[party]
        amount = qty * rate
        sales.add([f"R{n:04d}", None, party_id, name, place, f"RV-{n:03d}", at(start), at(end),
                   at(billed), order, product, at(start), at(end), qty, rate, amount, "INR", 1.0,
                   amount, kind, d.HANDLERS[0], d.HANDLERS[1]])  # fmt: skip
    sales.add(["Total", *([None] * (len(SALES_HEADERS) - 1))], bold=True)
    return [sales, purchase]


def extra() -> dict[str, Callable[[], list[Sheet]]]:
    """mock/extra/ name -> the sheets."""
    return {NAME: lambda: sheet(b.build())}


def section() -> list[str]:
    """What the planted lines show once the workbook is loaded and the products classed."""
    out = [
        "## Revenue classes and retention bases (SPEC-22 items 3 and 4)",
        "",
        f"`extra/{NAME}` is the data room's registers workbook with planted sales lines (rows "
        "R0001 to R0009 of the Sales Register). Load it with `fin ingest corvane "
        f"extra/{NAME} --kind registers`: it is held (`source_overlap`: it has the data room's "
        "invoices again) until `fin document delete-source` removes the data room's workbook. "
        "Then `fin map products corvane` lists the products; the classes Claude should propose are "
        "below (the user confirms them). Mark the licence vendor's line not a customer (`fin "
        "review confirm corvane <id> --customers --non-customer`).",
        "",
        "| Product | Class | Recurring |",
        "|---|---|---|",
        *(f"| {product} | {klass} | {recurs} |" for product, (klass, recurs) in CLASSES.items()),
        "",
        "What `fin analytics corvane` shows for the planted customers:",
        "",
        "- Larkspur Learning (FY23 400,000, none in FY24, FY25 450,000): a returning customer in "
        "the FY25 bridge, not a new one.",
        "- Tidewater Logistics (FY24 12 x 50,000 and an add-on 200,000; FY25 10 x 48,000): FY25 "
        "contraction 320,000 = product dropped 200,000 + volume 100,000 + price 20,000.",
        "- Marigold Diagnostics (FY24 300,000, none in FY25, billed 20 Jun 2025 for Jan to Mar "
        "2025): lost in FY25 and billed late within late_billing_months (6, fin's default).",
        "- Sandpiper Media (3,600,000 billed 1 Oct 2023 for 1 Oct 2023 to 30 Sep 2026): a "
        "run-rate of 1,200,000.00 at each period end it covers. With revenue_timing = "
        "annual_slices, `fin recast run` recognises 1,202,189.78 in Oct 2023 and 1,198,905.11 "
        "in Oct 2024 and in Oct 2025; with service_days it spreads by day.",
        f"- {d.LICENCE_VENDOR} (Partner incentive 250,000 in FY25): once marked not a customer, "
        "in the non_customer segment and out of retention, cohorts and the customer count, and "
        "out of core revenue in revenue_split (its non_customer_revenue).",
        "",
    ]
    return out

"""A synthetic registers workbook with the customer cases of SPEC-22 item 7
(`mock/extra/registers_customer_cases.xlsx`) and its part of mock/EXPECTED.md.

It is the data room's registers workbook with planted sales lines before the Total row, so
loading it is held until the data room's is removed: one customer under two spellings with one
customer id, and two customers of one group."""

from collections.abc import Callable
from datetime import date

from mock.generator import books as b
from mock.generator import data as d
from mock.generator.sources import SALES_HEADERS, Sheet, at, registers

NAME = "registers_customer_cases.xlsx"
PRODUCT = "Fleet analytics subscription"
KESTREL_A, KESTREL_B = "Kestrel Foods Pvt Ltd", "Kestrel Foods Private Limited"
HERON_RETAIL, HERON_TRADE = "Heron Retail Pvt Ltd", "Heron Wholesale Pvt Ltd"
GROUP = "Heron Holdings"
Line = tuple[int, str, str, date, date, date, str, int]
LINES: list[Line] = [
    (1111, KESTREL_A, "Nagpur", date(2023, 5, 1), date(2023, 5, 1), date(2024, 4, 30), "New",
     500000),
    (1111, KESTREL_B, "Nagpur", date(2024, 5, 1), date(2024, 5, 1), date(2025, 4, 30), "Recurring",
     550000),
    (1112, HERON_RETAIL, "Indore", date(2024, 7, 1), date(2024, 7, 1), date(2025, 6, 30), "New",
     300000),
    (1113, HERON_TRADE, "", date(2024, 9, 1), date(2024, 9, 1), date(2025, 8, 31), "New", 200000),
]  # fmt: skip


def sheet(books: b.Books) -> list[Sheet]:
    sales, purchase = registers(books)
    sales.bold.discard(len(sales.rows))
    sales.rows.pop()
    for n, (party_id, name, place, billed, start, end, order, amount) in enumerate(LINES, 1):
        sales.add([f"K{n:04d}", None, party_id, name, place or None, f"KC-{n:03d}", at(start),
                   at(end), at(billed), order, PRODUCT, at(start), at(end), 1, amount, amount,
                   "INR", 1.0, amount, "Subscription", d.HANDLERS[0], d.HANDLERS[1]])  # fmt: skip
    sales.add(["Total", *([None] * (len(SALES_HEADERS) - 1))], bold=True)
    return [sales, purchase]


def extra() -> dict[str, Callable[[], list[Sheet]]]:
    """mock/extra/ name -> the sheets."""
    return {NAME: lambda: sheet(b.build())}


def section() -> list[str]:
    """What the planted lines show once the workbook is loaded."""
    return [
        "## Duplicate customers and groups (SPEC-22 item 7)",
        "",
        f"`extra/{NAME}` is the data room's registers workbook with planted sales lines (rows "
        "K0001 to K0004 of the Sales Register). Load it with `fin ingest corvane "
        f"extra/{NAME} --kind registers`: it is held (`source_overlap`: it has the data room's "
        "invoices again) until `fin document delete-source` removes the data room's workbook.",
        "",
        f"- {KESTREL_A} (FY24 500,000) and {KESTREL_B} (FY25 550,000) share customer id 1111 "
        "and the same name once legal-form words are ignored: `fin customers duplicates "
        "corvane` proposes one merge of the later token into the earlier, for both reasons. "
        "Until the user confirms it, `fin analytics corvane` counts one merge waiting and shows "
        "the concentration if it were confirmed; once confirmed, the customer is retained in "
        "FY25, not lost and new.",
        f"- {HERON_RETAIL} (FY25 300,000, Indore) and {HERON_TRADE} (FY25 200,000, no location) "
        f"are two customers of one group, {GROUP}. Nothing in the register says so: Claude "
        "proposes the group with `fin customers group corvane <file.json>` and the user "
        "confirms it; the group basis then shows them as one unit of 500,000, and the group "
        "name is masked as a GROUP token.",
        f"- In the FY25 customer profile, {HERON_TRADE}'s location is 'not given'.",
        "",
    ]

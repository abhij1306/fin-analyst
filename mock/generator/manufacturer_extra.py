"""The SPEC-23 row 7 files of the mock set (mock/extra/manufacturer/): a synthetic manufacturer's
FY25 statements (interest income printed under revenue from operations), its stock summary export
(the shipped stock_summary profile reads it) and a plant report with the reading Claude would write
of it, and their EXPECTED.md section. Every figure is computed here, never typed."""

from datetime import date

from mock.generator.sources import Sheet

COMPANY = "Halberd Castings Private Limited"
CODE = "halberd"
FOLDER = "manufacturer"
STATEMENTS_FILE = f"{FOLDER}/halberd_fy25_statements.xlsx"
STOCK_FILE = f"{FOLDER}/halberd_stock_summary_fy25.xlsx"
PLANT_FILE = f"{FOLDER}/halberd_plant_report_fy25.xlsx"
READING_FILE = f"{FOLDER}/halberd_plant_report_fy25_reading.csv"
START, END = date(2024, 4, 1), date(2025, 3, 31)
LAKH = 100_000
UNIT = "(₹ in Lakhs)"

# item, stock group, unit, godown, rate (rupees), opening, inwards, outwards (quantities)
STOCK = [
    ("Pig Iron", "Raw Material", "MT", "Main Store", 45_000, 300, 5_000, 5_050),
    ("Steel Scrap", "Raw Material", "MT", "Main Store", 30_000, 400, 4_000, 4_100),
    ("Ferro Silicon", "Raw Material", "KG", "Main Store", 120, 8_000, 60_000, 58_000),
    ("Castings in Process", "Work in Process", "MT", "Shop Floor", 60_000, 150, 10_200, 10_170),
    ("Grey Iron Castings", "Finished Goods", "MT", "Despatch Yard", 70_000, 120, 10_170, 10_140),
    ("Bearings and Spares", "Stores & Spares", "NOS", "Main Store", 1_500, 1_200, 3_300, 2_840),
]
# the statements print inventories at cost less a provision for slow-moving stock: the stock
# summary's closing value less the inventories printed below (see section())
# (label, rupees or None for a heading, bold)
BALANCE_SHEET = [
    ("EQUITY AND LIABILITIES", None, True),
    ("(a) Equity share capital", 50_000_000, False),
    ("(b) Other equity", 125_000_000, False),
    ("Total equity", 175_000_000, True),
    ("Non-current liabilities", None, True),
    ("(a) Financial liabilities - Borrowings", 80_000_000, False),
    ("Total non-current liabilities", 80_000_000, True),
    ("Current liabilities", None, True),
    ("(b) Trade payables", 60_000_000, False),
    ("(c) Other current liabilities", 15_000_000, False),
    ("Total current liabilities", 75_000_000, True),
    ("TOTAL EQUITY AND LIABILITIES", 330_000_000, True),
    ("ASSETS", None, True),
    ("Non-current assets", None, True),
    ("(a) Property, plant and equipment", 180_000_000, False),
    ("Total non-current assets", 180_000_000, True),
    ("Current assets", None, True),
    ("(a) Inventories", 45_000_000, False),
    ("(b) Financial assets - Trade receivables", 70_000_000, False),
    ("(c) Financial assets - Cash and cash equivalents", 20_000_000, False),
    ("(d) Other current assets", 15_000_000, False),
    ("Total current assets", 150_000_000, True),
    ("TOTAL ASSETS", 330_000_000, True),
]
PROFIT_AND_LOSS = [
    ("Revenue from operations", None, True),
    ("Sale of products", 415_000_000, False),
    ("Interest income", 5_000_000, False),
    ("Total revenue from operations", 420_000_000, True),
    ("II. Other income", 2_000_000, False),
    ("III. Total income (I + II)", 422_000_000, True),
    ("IV. Expenses", None, True),
    ("Cost of materials consumed", 260_000_000, False),
    ("Changes in inventories of finished goods and work-in-progress", -3_000_000, False),
    ("Employee benefits expense", 40_000_000, False),
    ("Finance costs", 8_000_000, False),
    ("Depreciation and amortisation expense", 15_000_000, False),
    ("Other expenses", 60_000_000, False),
    ("Total expenses (IV)", 380_000_000, True),
    ("V. Profit before tax (III - IV)", 42_000_000, True),
    ("VI. Tax expense - Current tax", 10_500_000, False),
    ("VII. Profit for the year (V - VI)", 31_500_000, True),
]
# plant, measure, label as printed, unit, FY24, FY25
PLANT = [
    ("Unit 1 Foundry", "installed_capacity", "Installed capacity", "MT", 7_200, 7_200),
    ("Unit 1 Foundry", "production", "Production", "MT", 5_600, 6_100),
    ("Unit 2 Foundry", "installed_capacity", "Installed capacity", "MT", 4_800, 4_800),
    ("Unit 2 Foundry", "production", "Production", "MT", 3_700, 4_100),
]
PLANT_YEARS = ((date(2024, 3, 31), "FY 2023-24"), (END, "FY 2024-25"))


def _value(rupees: int) -> float:
    return round(rupees / LAKH, 2)


def _statement(title: str, heading: str, when: str, rows: list) -> Sheet:
    s = Sheet(title)
    s.add([COMPANY.upper()], bold=True)
    s.add([f"{heading} {when} {END.day}-{END:%b-%Y}"], bold=True)
    s.add([None, UNIT])
    s.add(
        ["Particulars", f"{'As at' if when == 'as at' else 'Year ended'} {END.day}-{END:%b-%Y}"],
        bold=True,
    )
    for label, rupees, bold in rows:
        s.add([label] if rupees is None else [label, _value(rupees)], bold=bold)
    return s


def statements() -> list[Sheet]:
    """The FY25 balance sheet and statement of profit and loss, in lakhs."""
    return [
        _statement("Balance Sheet", "Balance Sheet", "as at", BALANCE_SHEET),
        _statement(
            "Profit and Loss", "Statement of Profit and Loss", "for the year ended", PROFIT_AND_LOSS
        ),
    ]


def _stock_row(item: tuple) -> list:
    name, group, unit, godown, rate, opening, inward, outward = item
    closing = opening + inward - outward
    pairs = [(q, q * rate) for q in (opening, inward, outward, closing)]
    return [name, group, unit, godown, *(v for pair in pairs for v in pair)]


def stock_closing() -> int:
    return sum(_stock_row(item)[-1] for item in STOCK)


def inventories() -> int:
    return next(v for label, v, _ in BALANCE_SHEET if label == "(a) Inventories")


def stock_summary() -> list[Sheet]:
    """The FY25 stock summary as the accounting system exports it: one row per item."""
    s = Sheet("Stock Summary")
    period = f"{START.day}-{START:%b-%Y} to {END.day}-{END:%b-%Y}"
    for line in (COMPANY, "Stock Summary (Rs. in Rupees)", period):
        s.add([line])
    s.add(
        [
            "Item",
            "Stock Group",
            "Unit",
            "Godown",
            "Opening Quantity",
            "Opening Value",
            "Inwards Quantity",
            "Inwards Value",
            "Outwards Quantity",
            "Outwards Value",
            "Closing Quantity",
            "Closing Value",
        ],
        bold=True,
    )
    rows = [_stock_row(item) for item in STOCK]
    for row in rows:
        s.add(row)
    totals = [sum(r[i] for r in rows) if i % 2 == 1 else None for i in range(4, 12)]
    s.add(["Grand Total", None, None, None, *totals], bold=True)
    return [s]


def plant_report() -> list[Sheet]:
    """The plant report: installed capacity and production per plant, two years."""
    s = Sheet("Production")
    s.add([COMPANY])
    s.add([f"Plant performance report for the year ended {END.day}-{END:%b-%Y}"])
    s.add(["Plant", "Particulars", "Unit", *(name for _, name in PLANT_YEARS)], bold=True)
    for plant, _, label, unit, *values in PLANT:
        s.add([plant, label, unit, *values])
    return [s]


def reading() -> str:
    """The reading Claude writes of the plant report (`fin figures load`)."""
    lines = ["scope,period_end,period_months,item,measure,unit_of_measure,value_as_printed,source"]
    for row, (plant, measure, _, unit, *values) in enumerate(PLANT, 4):
        for (end, _), column, value in zip(PLANT_YEARS, "DE", values, strict=True):
            lines.append(
                f'standalone,{end:%Y-%m-%d},12,{plant},{measure},{unit},"{value:,}",'
                f"Production!{column}{row}"
            )
    return "\n".join(lines) + "\n"


def extra() -> dict:
    return {STATEMENTS_FILE: statements, STOCK_FILE: stock_summary, PLANT_FILE: plant_report}


def texts() -> dict[str, str]:
    return {READING_FILE: reading()}


def _total(measure: str, column: int) -> int:
    return sum(row[column] for row in PLANT if row[1] == measure)


def section() -> list[str]:
    groups = sorted({item[1] for item in STOCK})
    revenue = dict((label, v) for label, v, _ in PROFIT_AND_LOSS)
    return [
        "## A manufacturer: operating figures and stock (SPEC-23 row 7)",
        "",
        f"The company `{CODE}` ({COMPANY}, synthetic) under `mock/extra/{FOLDER}/`.",
        "",
        f"- `{STATEMENTS_FILE}`: FY25 balance sheet and statement of profit and loss in lakhs. "
        f"Interest income ({revenue['Interest income']:,} rupees) is printed under revenue from "
        "operations, and there is no interest expended line and no credit charge: no "
        "net interest income, cost to income or credit cost is shown (no lender switch), and "
        "assets to equity is under solvency. Sale of products waits for a mapping "
        "(`fin map propose`).",
        f"- `{STOCK_FILE}`: the FY25 stock summary, {len(STOCK)} items in {len(groups)} stock "
        f"groups ({', '.join(groups)}). With an engagement open, `fin ingest {CODE} <file> "
        "--kind stock` reads it with the shipped stock_summary profile (the Grand Total row "
        f"skipped) and lists {len(groups)} stock groups waiting for a class (`fin map stock "
        f"{CODE}`, then `fin review --stock`). Its closing value is {stock_closing():,} rupees; "
        f"the balance sheet prints inventories at {inventories():,} rupees (net of a provision "
        f"for slow-moving stock); the difference of {stock_closing() - inventories():,} rupees "
        "is over the cross_document tolerance, so the load records a stock_differs finding "
        "(`stock_vs_inventories`), shown neutrally for the user to accept or query.",
        f"- `{PLANT_FILE}` and its reading `{READING_FILE}`: installed capacity and "
        f"production of {len({row[0] for row in PLANT})} plants for FY24 and FY25, in MT. "
        f"`fin figures load {CODE} <reading> --from <report>` is E726 until the measures "
        "production and installed_capacity are confirmed (`fin pack propose "
        f"{CODE} manufacturing` proposes them); then it loads {len(PLANT) * 2} figures, read by "
        f"Claude. FY25 production totals {_total('production', 5):,} MT against an installed "
        f"capacity of {_total('installed_capacity', 5):,} MT.",
        "",
    ]

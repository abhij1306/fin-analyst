"""Its part of mock/EXPECTED.md: one engagement built from the data room's FY24 documents, with what
fin shows for SPEC-22 items 5, 12, 13 and 14 and SPEC-23 rows 3, 5 and 6. Its files are texts
under `mock/extra/`: a data-folder data pack list (a template, `fin template propose`) and a
saved check's SQL. Every figure is computed here from the books, the statements and the register
rows, never typed:

- reported EBITDA is profit before tax + finance costs + depreciation - other income of the audited
  statements (the `ebitda_excludes` rule's default, docs/product.md);
- the investor total is reported EBITDA + the accepted rows in both views + the investor's own, the
  seller total the same with the seller's own (item 12);
- the margin bridge's step 2 is the trial balance's revenue ledgers (credits) less Purchase of
  Licences, step 3 the statements' revenue less purchases of stock-in-trade, step 4 revenue less
  EBITDA (item 5);
- a ratio is rounded half up to six places."""

from decimal import Decimal

from mock.generator import books as b
from mock.generator import data as d
from mock.generator import register_expected as rx
from mock.generator import reports as r
from mock.generator import statements as st

PERIOD = "FY24"
TB_FILE = "corvane_tb_fy24_2024-05-12.xlsx"
STATEMENTS_FILE = "corvane_fy24_audited_statements.xlsx"
WALK_FILE = "walk_sheet_fy23-fy25.xlsx"
PACK_FILE = "templates/data_pack.toml"
CHECK_NAME, CHECK_FILE = "billed_before_service", "checks/billed_before_service.sql"
METRIC = ("licence_cost_to_revenue", "purchases_stock_in_trade / revenue")
PACK = {  # item -> (kind, periods, priority, title)
    "statements": ("statements", "annual", "high", "Audited financial statements"),
    "trial_balance": ("trial_balance", "all", "high", "Trial balance at each period end"),
    "registers": ("registers", "all", "high", "Sales and purchase registers"),
    "payroll": ("payroll", "latest", "medium", "Employee master at the latest year end"),
}
CHECK_SQL = (
    "SELECT period, 'invoice ' || invoice_no || ' billed before its service started'"
    " AS description,\n"
    "    file_id, amount_inr AS amount\n"
    "FROM sales_lines\n"
    "WHERE period IS NOT NULL AND invoice_date < service_start\n"
)


def _figures(period: str) -> dict[str, int]:
    return st.printed(b.build(), period, True)


def ebitda(period: str) -> int:
    f = _figures(period)
    return f["pbt"] + f["finance_cost"] + f["depreciation"] - f["other_income"]


def _walk(period: str, view: str) -> int:
    """The EBITDA effect of the walk sheet's rows of one period in one view only (`both`: the
    one-offs, in both views)."""
    if view == "both":
        return sum(a for when, _, a, _ in d.ONE_OFFS if b.period_of(when) == period)
    return sum(-cost for p, _, cost, _, _, v in r.VIEW_ROWS if p == period and v == view)


def totals(period: str) -> dict[str, int]:
    """Reported, adjusted (both views), investor and seller EBITDA once every row is accepted."""
    reported = ebitda(period)
    both = reported + _walk(period, "both")
    return {"reported_ebitda": reported, "adjusted_ebitda": both,
            "investor_ebitda": both + _walk(period, "investor"),
            "seller_ebitda": both + _walk(period, "seller")}  # fmt: skip


def margin_bridge() -> list[tuple[str, Decimal, Decimal]]:
    """(name, revenue, cost) of steps 2 to 4 for FY24."""
    books, f = b.build(), _figures(PERIOD)
    ledgers = b.balances(books, PERIOD)
    revenue = -sum(v for k, v in ledgers.items() if d.LEDGERS.get(k, ("", ""))[1] == "revenue")
    cost = ledgers[d.LICENCE_LEDGER]
    return [
        ("ledger_material_margin", Decimal(revenue), Decimal(cost)),
        ("gross_margin", Decimal(f["revenue"]), Decimal(f["purchases_stock_in_trade"])),
        ("reported_ebitda", Decimal(f["revenue"]), Decimal(f["revenue"] - ebitda(PERIOD))),
    ]


def metric() -> dict[str, Decimal | None]:
    """The saved metric's value per year the FY24 statements hold (FY24 and its FY23 column)."""
    out = {}
    for period in ("FY23", PERIOD):
        f = _figures(period)
        out[period] = rx.div6(f["purchases_stock_in_trade"], f["revenue"])
    return out


def check_flags() -> list[tuple[str, str, Decimal]]:
    """(period, invoice, amount) of every annual or stub line billed before its service started."""
    return [
        (line.period, number, line.amount)
        for line, number in zip(rx.data_room(), _numbers(), strict=True)
        if line.period and line.billed < line.start
    ]


def _numbers() -> list[str]:
    from mock.generator.sources import registers

    return [row[5] for row in registers(b.build())[0].rows[1:] if row[0] != "Total"]


def requests() -> dict[str, tuple[str, list[str]]]:
    """Item -> (status, periods missing) once the FY24 statements, the FY24 trial balance and the
    registers are loaded."""
    every = [*d.ANNUAL, d.STUB]
    have = {"statements": [PERIOD], "trial_balance": [PERIOD], "registers": every, "payroll": []}
    wants = {"annual": list(d.ANNUAL), "all": every, "latest": [d.ANNUAL[-1]]}
    out = {}
    for item, (_, periods, _, _) in PACK.items():
        missing = [p for p in wants[periods] if p not in have[item]]
        status = "partly" if missing else "loaded"
        if len(missing) == len(wants[periods]):
            status = "missing"
        out[item] = (status, missing if status == "partly" else [])
    return out


def texts() -> dict[str, str]:
    """mock/extra/ name -> text: the data pack list and the saved check's SQL."""
    pack = []
    for item, (kind, periods, priority, title) in PACK.items():
        pack += [f"[{item}]", f'title = "{title}"', f'kind = "{kind}"', f'periods = "{periods}"',
                 f'priority = "{priority}"', ""]  # fmt: skip
    return {PACK_FILE: "\n".join(pack).rstrip() + "\n", CHECK_FILE: CHECK_SQL}


def _rs(x: int | Decimal) -> str:
    return rx._rs(x)


def section() -> list[str]:
    name, formula = METRIC
    out = [
        "## One engagement on the FY24 documents: views, margins, databook, saved items and "
        "requests (SPEC-22 items 5, 12, 13, 14; SPEC-23 rows 3, 5, 6)",
        "",
        f"On the engagement above, load `02_auditor/{STATEMENTS_FILE}`, "
        f"`01_company/trial_balances/{TB_FILE}` (ledgers mapped as above) and the data room's "
        f"registers, then `fin adjust import corvane extra/{WALK_FILE}` and accept every row "
        "(the user's call). The walk sheet's two FY24 rows are in one view each:",
        "",
        "| Period | Row | View | EBITDA effect |",
        "|---|---|---|---|",
        *(f"| {p} | {what} | {view} | {_rs(-cost)} |" for p, what, cost, _, _, view in r.VIEW_ROWS),
        "",
        "Adjusted EBITDA in both views (`adjusted_ebitda`, the Bridge screen, the databook):",
        "",
        "| Period | Reported | Adjusted (both views) | Investor | Seller |",
        "|---|---|---|---|---|",
    ]
    for period in ("FY23", PERIOD):
        t = totals(period)
        out.append(f"| {period} | " + " | ".join(_rs(v) for v in t.values()) + " |")
    out += [
        "",
        "FY25 needs the FY25 annual report: then all three read "
        f"{_rs(totals('FY25')['adjusted_ebitda'])} (its one row is in both views).",
        "",
        "Margin bridge FY24 (`margin_bridge`, steps 2 to 4, all `confirmed`; step 1 needs the "
        "Purchase Ids of the margin cases workbook):",
        "",
        "| Step | Revenue | Cost | Margin | Share |",
        "|---|---|---|---|---|",
        *(
            f"| {n} | {_rs(rev)} | {_rs(cost)} | {_rs(rev - cost)} | {rx.div6(rev - cost, rev)} |"
            for n, rev, cost in margin_bridge()
        ),
        "",
        "Databook (`fin databook corvane`): `exports/corvane/databook/<run_id>/databook.xlsx` and "
        "`manifest.json` (company, run, unit, data hash, check counts); a second run writes a "
        "second folder with the same data hash. Its Checks sheet (the last sheet) reads 0 for "
        "the bridge end less adjusted EBITDA (FY23 and FY24, investor and seller views), the "
        "sales register total less audited revenue (FY23 "
        f"{_rs(rx.invoiced(rx.data_room())['FY23'])}, FY24 "
        f"{_rs(rx.invoiced(rx.data_room())['FY24'])}) and the customers' core revenue less the "
        "revenue split's; FY25's register check is not computed (no revenue in the statements). "
        "No check reads `not 0`.",
        "",
        f'Saved metric (SPEC-23 row 3): `fin metric propose {name} "{formula}" --unit ratio '
        '--label "Licence cost to revenue" --category profitability --definition ...`, '
        "confirmed by the user: " + ", ".join(f"{p} {v}" for p, v in metric().items()) + ".",
        "",
        f"Saved check (SPEC-23 row 5): `fin check propose corvane {CHECK_NAME} --sql "
        f"extra/{CHECK_FILE} --definition ...` returns one flag; once confirmed, `fin forensic "
        f"run corvane` flags it as `check:{CHECK_NAME}`: "
        + "; ".join(f"{p} {n} {_rs(a)}" for p, n, a in check_flags())
        + " (the renewal billed "
        "ahead).",
        "",
        f"Data pack list (SPEC-23 row 6, a data-folder template): `fin template propose "
        f"data_pack --from extra/{PACK_FILE}`, confirmed by the user, replaces fin's list; "
        "`fin requests corvane` then reads it:",
        "",
        "| Item | Status | Periods missing |",
        "|---|---|---|",
        *(f"| {i} | {s} | {', '.join(m) or '-'} |" for i, (s, m) in requests().items()),
        "",
    ]
    return out

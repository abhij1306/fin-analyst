"""A synthetic management figures sheet (`mock/extra/management_figures.xlsx`, SPEC-22 item 2) and
its part of mock/EXPECTED.md: one management figure of each verdict against the books, each
derived from the audited statements so the verdict holds."""

from collections.abc import Callable
from decimal import Decimal

from mock.generator import books as b
from mock.generator import data as d
from mock.generator import statements as st
from mock.generator.sources import Sheet

NAME = "management_figures.xlsx"
SHEET = "KPIs"
FIRST_ROW = 4


def _books(books: b.Books, period: str) -> dict[str, int]:
    f = st.printed(books, period, True)
    return {"revenue": f["revenue"], "ebitda": f["pbt"] + f["finance_cost"] + f["depreciation"]}


def claims(books: b.Books) -> list[tuple[str, str, Decimal, Decimal | None, str]]:
    """(measure, period, the figure as stated, the books figure or None, the verdict)."""
    fy23, fy24, fy25 = (_books(books, p) for p in d.ANNUAL)
    fy24_stated = Decimal(fy24["revenue"] * 102 // 100)
    return [
        ("revenue", "FY25", Decimal(fy25["revenue"]), Decimal(fy25["revenue"]), "ties"),
        (
            "ebitda",
            "FY25",
            Decimal(fy25["ebitda"] + 500000),
            Decimal(fy25["ebitda"]),
            "books_lower",
        ),
        ("revenue", "FY24", fy24_stated, Decimal(fy24["revenue"]), "books_lower"),
        (
            "revenue",
            "FY23",
            Decimal(fy23["revenue"] - 300000),
            Decimal(fy23["revenue"]),
            "books_higher",
        ),
        ("net_retention", "FY23", Decimal("1.08"), None, "no_books_figure"),
    ]


def sheet(books: b.Books) -> list[Sheet]:
    s = Sheet(SHEET)
    s.add([f"{d.COMPANY}: management KPIs (MIS pack)"])
    s.add(["Amounts in rupees; retention as a fraction"])
    s.add(["Measure", "Period", "Value"])
    for measure, period, stated, _, _ in claims(books):
        s.add([measure, period, float(stated) if measure.endswith("retention") else int(stated)])
    return [s]


def extra() -> dict[str, Callable[[], list[Sheet]]]:
    """mock/extra/ name -> the sheets."""
    return {NAME: lambda: sheet(b.build())}


def _shown(value: Decimal | None, measure: str) -> str:
    if value is None:
        return "-"
    return f"{value:.2f}" if measure.endswith("retention") else f"{int(value):,}"


def section(books: b.Books) -> list[str]:
    """What `fin claims list corvane` shows once each figure is added from the sheet."""
    out = [
        "## Management figures against the books (SPEC-22)",
        "",
        f"`extra/{NAME}` is a synthetic MIS pack. Add each row with `fin claims add corvane "
        f"--measure <m> --period <p> --value <v> --file {NAME} --ref {SHEET}!C<row>` once the "
        "audited statements are loaded and the engagement is open. With rule source_conflict at "
        "fin's default (conservative) the figure used is the lower of the two; with "
        "claim_close_pct 0.05 the FY24 revenue row is `close` instead.",
        "",
        "| Row | Measure | Period | Stated | Books | Verdict |",
        "|---|---|---|---|---|---|",
    ]
    for n, (measure, period, stated, books_value, verdict) in enumerate(claims(books)):
        out.append(
            f"| {SHEET}!C{FIRST_ROW + n} | {measure} | {period} | {_shown(stated, measure)} | "
            f"{_shown(books_value, measure)} | {verdict} |"
        )
    return [*out, ""]

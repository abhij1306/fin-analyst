"""sales_register_vs_statements and purchase_register_vs_statements: each year's register against
the figure the company reports (docs/diligence.md, "Registers and the reported figures"), one line
per annual period.

Left is the register's Amount in Rs (before GST) by invoice date, right the standalone statements'
figure: revenue, after the trial balance ledgers that alone explain the whole difference (scrap in
other income, incentives and accruals the register does not hold: `causes.apart`); or what was
bought, purchases of stock-in-trade plus cost of materials consumed with the change in raw material
stock added back. Materials consumed without both years' raw material stock is not what was bought:
the line is not_reconciled and gives both figures. A register above the reported figure lists what
in it can explain the amount (`causes.py`). The note says what the comparison leaves out; fin works
out none of it.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.diligence.engagement import rupees
from fin.periods import stored
from fin.reconcile import causes
from fin.reconcile.base import ZERO, Computed, count_text, make_line
from fin.reconcile.tb_vs_statements import statement_figures

PURCHASES, MATERIALS, STOCK = "purchases_stock_in_trade", "cost_of_materials", "raw_materials"


@dataclass(frozen=True)
class Spec:
    name: str
    kind: str
    accounts: tuple[str, ...]
    what: str
    left_out: str


SALES = Spec(
    "sales_register_vs_statements", "sales", ("revenue",), "revenue",
    "reported may also hold credit notes, other operating income and unbilled or deferred revenue",
)  # fmt: skip
PURCHASE = Spec(
    "purchase_register_vs_statements", "purchase", (PURCHASES, MATERIALS), "purchases",
    "reported may also hold debit notes, freight and duties; the register may hold other expenses "
    "or fixed assets",
)  # fmt: skip
SPECS = (SALES, PURCHASE)
REGISTER = """
SELECT s.file_id, s.file_name, r.sheet, count(*), sum(r.amount_inr),
    count(*) FILTER (WHERE r.amount_inr < 0), sum(r.amount_inr) FILTER (WHERE r.amount_inr < 0)
FROM register_lines r JOIN source_files s USING (file_id)
WHERE s.engagement_id = ? AND s.status = 'loaded' AND r.kind = ? AND r.invoice_date BETWEEN ? AND ?
GROUP BY ALL ORDER BY count(*) DESC, s.file_id, r.sheet
"""


def _register(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, spec: Spec
) -> list[Any]:
    """Per file and sheet with lines of the year: file id and name, sheet, lines, amount, and the
    negative ones' count and amount."""
    if period not in engagement["periods"].split(","):
        return []
    year = stored(con)[period]
    params = [engagement["engagement_id"], spec.kind, year.start, year.end]
    return con.execute(REGISTER, params).fetchall()


def _reported(
    con: duckdb.DuckDBPyConnection, period: str, spec: Spec
) -> dict[str, tuple[Decimal, str]]:
    figures = {a: (Decimal(v), s) for a, v, s in statement_figures(con, period)}
    return {a: figures[a] for a in spec.accounts if a in figures}


def applies(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, spec: Spec
) -> bool:
    """The annual period has register lines and a reported figure."""
    return bool(_register(con, engagement, period, spec)) and bool(_reported(con, period, spec))


def _stock_change(con: duckdb.DuckDBPyConnection, period: str) -> Decimal | None:
    """Closing less opening raw material stock, the opening being the closing of the year just
    before (in the engagement or not); None when a year's figure is not loaded."""
    before, now = (
        {a: v for a, v, _ in statement_figures(con, year)}.get(STOCK) if year else None
        for year in (stored(con)[period].previous, period)
    )
    return None if before is None or now is None else now - before


def compute(
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    period: str,
    spec: Spec,
) -> Computed:
    """The year's line. E840 without register lines or a reported figure."""
    register, reported = _register(con, engagement, period, spec), _reported(con, period, spec)
    if not register or not reported:
        raise ReconCannotRun(
            f"{company} {period}: needs a loaded {spec.kind} register with invoices of the year "
            f"and the reported {spec.what} (standalone statements); nothing recorded"
        )
    total, credits_ = (sum((row[n] or ZERO for row in register), ZERO) for n in (4, 6))
    negative = sum(row[5] for row in register)
    right = sum((value for value, _ in reported.values()), ZERO)
    note, kind = spec.left_out, None
    if negative:
        note = f"the register includes {negative} negative lines, {rupees(credits_)}; {note}"
    if MATERIALS in reported:
        change = _stock_change(con, period)
        if change is None:
            kind = "not_reconciled"
            note = (
                f"register {rupees(total)}, reported {rupees(right)}, not compared: materials are "
                f"what was consumed, and both years' raw material stock is not loaded; {note}"
            )
        else:
            right += change
            note = f"reported includes {rupees(change)}, the raw material stock change; {note}"
    year = stored(con)[period]
    apart = (
        causes.apart(con, engagement["engagement_id"], period, total - right)
        if spec is SALES else []
    )  # fmt: skip
    if apart:
        moved = sum((x["difference"] for x in apart), ZERO)
        note = (
            f"reported {rupees(right)}; the trial balance ledgers listed below make up the whole "
            f"difference of {rupees(total - right)} (inferred from the amounts) and are allowed for"
        )
        right += moved
    above = ZERO if kind else total - right
    found = causes.lines(con, engagement, (period, year.start, year.end), spec.kind, above)
    note = "; ".join(x for x in (causes.summary(found), note) if x)
    line = make_line(
        "reported", f"{spec.what} {period}", total, right,
        count_text({(row[1], row[2]): row[3] for row in register}),
        "; ".join(source for _, source in reported.values()), kind=kind,
        account=next(iter(reported)), note=note,
    )  # fmt: skip
    return Computed([line, *apart, *found], min(row[0] for row in register), None)

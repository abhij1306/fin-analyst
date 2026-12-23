"""sales_register_vs_statements and purchase_register_vs_statements: each year's register against
the figure the company reports (docs/diligence.md, "Registers and the reported figures"), one line
per annual period.

Left is the register's Amount in Rs (before GST) by invoice date, right the standalone statements'
figure: revenue; or what was bought, purchases of stock-in-trade plus cost of materials consumed
with the change in raw material stock added back. Materials consumed without both years' raw
material stock is not what was bought: the line is not_reconciled and gives both figures. The note
says what the comparison leaves out; fin works out none of it.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.diligence.engagement import rupees
from fin.periods import stored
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
    "the register is what was invoiced; credit notes, other operating income and unbilled or "
    "deferred revenue may be in the reported figure and not in it",
)  # fmt: skip
PURCHASE = Spec(
    "purchase_register_vs_statements", "purchase", (PURCHASES, MATERIALS), "purchases",
    "debit notes, freight and duties may be in the reported figure and not in the register; the "
    "register may hold purchases reported as other expenses or fixed assets",
)  # fmt: skip
SPECS = (SALES, PURCHASE)
REGISTER = """
SELECT min(s.file_id), min(s.file_name), min(r.sheet), count(*), sum(r.amount_inr),
    count(*) FILTER (WHERE r.amount_inr < 0), sum(r.amount_inr) FILTER (WHERE r.amount_inr < 0)
FROM register_lines r JOIN source_files s USING (file_id)
WHERE s.engagement_id = ? AND s.status = 'loaded' AND r.kind = ? AND r.invoice_date BETWEEN ? AND ?
"""


def _register(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, spec: Spec
) -> Any:
    if period not in engagement["periods"].split(","):
        return None
    year = stored(con)[period]
    row = con.execute(
        REGISTER, [engagement["engagement_id"], spec.kind, year.start, year.end]
    ).fetchone()
    return row if row and row[3] else None


def _reported(
    con: duckdb.DuckDBPyConnection, period: str, spec: Spec
) -> dict[str, tuple[Decimal, str]]:
    figures = {a: (Decimal(v), s) for a, v, s in statement_figures(con, period)}
    return {a: figures[a] for a in spec.accounts if a in figures}


def applies(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str, spec: Spec
) -> bool:
    """The annual period has register lines and a reported figure."""
    return _register(con, engagement, period, spec) is not None and bool(
        _reported(con, period, spec)
    )


def _stock_change(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str
) -> Decimal | None:
    """Closing less opening raw material stock; None when a year's figure is not loaded."""
    years = engagement["periods"].split(",")
    at = years.index(period)
    found = [
        dict((a, v) for a, v, _ in statement_figures(con, year)).get(STOCK)
        for year in years[max(at - 1, 0) : at + 1]
    ]
    before, now = found if len(found) == 2 else (None, None)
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
    if register is None or not reported:
        raise ReconCannotRun(
            f"{company} {period}: needs a loaded {spec.kind} register with invoices of the year "
            f"and the reported {spec.what} (standalone statements); nothing recorded"
        )
    fid, name, sheet, count, total, negative, credits_ = register
    right = sum((value for value, _ in reported.values()), ZERO)
    note, kind = spec.left_out, None
    if negative:
        note = f"the register includes {negative} negative lines, {rupees(credits_)}; {note}"
    if MATERIALS in reported:
        change = _stock_change(con, engagement, period)
        if change is None:
            kind = "not_reconciled"
            note = (
                f"register {rupees(total)}, reported {rupees(right)}, not compared: cost of "
                "materials is what was consumed, and the raw material stock of this year and the "
                f"year before is not loaded; {note}"
            )
        else:
            right += change
            note = f"reported includes {rupees(change)}, the raw material stock change; {note}"
    line = make_line(
        "reported", f"{spec.what} {period}", total, right, count_text(name, sheet, count),
        "; ".join(source for _, source in reported.values()), kind=kind,
        account=next(iter(reported)), note=note,
    )  # fmt: skip
    return Computed([line], fid, None)

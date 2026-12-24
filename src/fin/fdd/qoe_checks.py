"""Quality of earnings checks (SPEC-22 item 11, docs/product.md F8): `fin fdd checks <co>` and a
block of the report's Quality of earnings section. Each check describes; none gives a severity.

- stale receivables: invoices open at a year end that are more than `stale_receivable_years`
  (rule) old, beside the doubtful debts provision (unknown, not 0, with no provision ledger
  confirmed; `qoe_stale_receivables`);
- one-off income: a revenue or other-income ledger with one voucher at or above the engagement's
  query threshold that is more than half its year (`qoe_one_off_income`);
- general expense ledgers: an expense ledger named sundry, miscellaneous, other or general at or
  above the threshold (`qoe_general_expenses`);
- cash conversion: a describing line for each year whose CFO / EBITDA is below
  `cash_conversion_note` (rule), from `ebitda_to_cash`;
- receivable, inventory and payable days by year (`metrics_wide`).

Every figure and comparison is computed in SQL; the rules are read before the connection opens and
each output names where its value came from.
"""

from pathlib import Path
from typing import Any, cast

import duckdb

from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import require_open
from fin.paths import company_db_path
from fin.playbook.resolve import Resolved, rule

RULES = ("stale_receivable_years", "cash_conversion_note")

CASH_SQL = """
SELECT period, scope, cfo, ebitda, round(cash_conversion, 2) AS cash_conversion,
    cash_conversion < $note AS below
FROM ebitda_to_cash
WHERE ($scope IS NULL OR scope = $scope)
ORDER BY scope, period
"""
DAYS_SQL = """
SELECT m.period, m.scope, CAST(round(m.receivable_days) AS INTEGER) AS receivable_days,
    CAST(round(m.inventory_days) AS INTEGER) AS inventory_days,
    CAST(round(m.payable_days) AS INTEGER) AS payable_days
FROM metrics_wide m JOIN engagement_periods p ON p.period = m.period AND p.scope = m.scope
WHERE ($scope IS NULL OR m.scope = $scope)
ORDER BY m.scope, m.period
"""


def settings(root: Path, company: str) -> dict[str, Resolved]:
    """The rules the checks use, for the company's open engagement (E712 for an unreadable
    playbook)."""
    return {name: rule(root, company, name) for name in RULES}


def collect(
    con: duckdb.DuckDBPyConnection, rules: dict[str, Resolved], scope: str | None = None
) -> dict[str, Any]:
    """The checks' rows on an open connection; `scope` None: every scope."""
    years = cast(int, rules["stale_receivable_years"].value)
    note = rules["cash_conversion_note"].value
    cash = fetch_dicts(con, CASH_SQL, {"note": note, "scope": scope})
    return {
        "rules": {name: {"value": r.shown, "source": r.source} for name, r in rules.items()},
        "stale_receivables": fetch_dicts(con, "SELECT * FROM qoe_stale_receivables(?)", [years]),
        "one_off_income": fetch_dicts(con, "SELECT * FROM qoe_one_off_income"),
        "general_expenses": fetch_dicts(con, "SELECT * FROM qoe_general_expenses"),
        "cash_conversion": cash,
        "days": fetch_dicts(con, DAYS_SQL, {"scope": scope}),
    }


def run_checks(root: Path, company: str) -> dict[str, Any]:
    """The checks for the company's open engagement (E803 without one)."""
    rules = settings(root, company)
    with connect(company_db_path(root, company)) as con:
        require_open(con, company)
        return collect(con, rules)


def known(value: Any) -> str:
    """The value, or "not known" for a missing one (never 0)."""
    return "not known" if value is None else str(value)


def cash_line(r: dict[str, Any], rules: dict[str, Any], money: Any = str) -> str:
    """The describing line of a year's cash conversion; `money` formats an amount."""
    note = rules["cash_conversion_note"]
    if r["cash_conversion"] is None:
        if r["cfo"] is not None and r["ebitda"] is not None:
            return (
                f"{r['period']} ({r['scope']}): CFO {money(r['cfo'])} on EBITDA "
                f"{money(r['ebitda'])}, CFO / EBITDA not meaningful: EBITDA is not positive"
            )
        return (
            f"{r['period']} ({r['scope']}): CFO / EBITDA not known (no cash flow statement or "
            "EBITDA loaded for the year)"
        )
    return (
        f"{r['period']} ({r['scope']}): CFO {money(r['cfo'])} on EBITDA {money(r['ebitda'])}, "
        f"CFO / EBITDA {r['cash_conversion']}, below {note['value']} "
        f"(cash_conversion_note, {note['source']})"
    )


def text(result: dict[str, Any]) -> str:
    """The checks as lines for the terminal."""
    rules = result["rules"]
    stale = rules["stale_receivable_years"]
    out = [f"Receivables open more than {stale['value']} years at a year end "
           f"(stale_receivable_years, {stale['source']}):"]  # fmt: skip
    out += [
        f"  {r['period']} ({r['year_end']}): {known(r['stale_invoices'])} invoices, open "
        f"{known(r['stale_open_inr'])}"
        + (f", date not known {d}" if (d := r["date_not_known_inr"]) is not None else "")
        + f"; doubtful debts provision {known(r['provision_inr'])}"
        + (f" ({r['note']})" if r["note"] else "")
        for r in result["stale_receivables"]
    ] or ["  no bank vs invoices run (`fin reconcile <co> bank_vs_invoices`): not known"]
    out.append("Income ledgers with one voucher that is most of the ledger's year:")
    out += [
        f"  {r['period']} {r['ledger']}: {r['entry_date']} {r['voucher_type'] or ''} "
        f"{r['voucher_no'] or ''} {r['amount']} of {r['ledger_year']} ({r['file_name']} "
        f"{r['source']})"
        for r in result["one_off_income"]
    ] or ["  none at or above the query threshold"]
    out.append("Expense ledgers named general (sundry, miscellaneous, other, general):")
    out += [
        f"  {r['period']} {r['ledger']}: {r['amount']} ({r['file_name']} {r['source']})"
        for r in result["general_expenses"]
    ] or ["  none at or above the query threshold"]
    out.append("Cash conversion:")
    out += [
        "  " + cash_line(r, rules)
        for r in result["cash_conversion"]
        if r["below"] or r["cash_conversion"] is None
    ] or ["  no year below the note level"]
    out.append("Receivable, inventory and payable days:")
    out += [
        f"  {r['period']} ({r['scope']}): {known(r['receivable_days'])}, "
        f"{known(r['inventory_days'])}, {known(r['payable_days'])}"
        for r in result["days"]
    ] or ["  no statements loaded for the engagement's years"]
    return "\n".join(out)

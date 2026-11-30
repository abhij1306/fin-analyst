"""The FDD report's "Quality of earnings checks" block (SPEC-22 item 11, `fin.fdd.qoe_checks`):
the same checks as `fin fdd checks`, for the report's scope. It describes; no severity."""

from typing import Any

from fin.config import Display
from fin.fdd.qoe_checks import cash_line
from fin.report.dd_tables import _label, _m
from fin.report.tables import table


def section(data: dict[str, Any], unit: Display) -> str:
    """The block's Markdown."""
    checks, stub = data["qoe_checks"], data["stub"]
    rules = checks["rules"]
    stale = rules["stale_receivable_years"]
    parts = [
        f"**Receivables open more than {stale['value']} years at a year end** "
        f"(stale_receivable_years, {stale['source']})",
        table(
            ["Period", "Year end", "Invoices", "Open", "Doubtful debts provision", "Note"],
            [
                [_label(r["period"], stub), str(r["year_end"]), str(r["stale_invoices"]),
                 _m(r["stale_open_inr"], unit),
                 _m(r["provision_inr"], unit) if r["provision_inr"] is not None else "not known",
                 r["note"] or ""]
                for r in checks["stale_receivables"]
            ],
            "No bank vs invoices reconciliation has run, so the receivables open at a year end "
            "are not known.",
        ),
        "**Income ledgers with one voucher that is most of the ledger's year**",
        table(
            ["Period", "Ledger", "Date", "Voucher", "Amount", "Ledger's year", "Source"],
            [
                [_label(r["period"], stub), r["ledger"], str(r["entry_date"]),
                 " ".join(x for x in (r["voucher_type"], r["voucher_no"]) if x),
                 _m(r["amount"], unit), _m(r["ledger_year"], unit),
                 f"{r['file_name']} {r['source']}"]
                for r in checks["one_off_income"]
            ],
            "No income ledger has one voucher at or above the query threshold that is most of "
            "its year.",
        ),
        "**Expense ledgers named general (sundry, miscellaneous, other, general)**",
        table(
            ["Period", "Ledger", "Group", "Closing", "Source"],
            [
                [_label(r["period"], stub), r["ledger"], r["tally_group"] or "",
                 _m(r["amount"], unit), f"{r['file_name']} {r['source']}"]
                for r in checks["general_expenses"]
            ],
            "No general expense ledger at or above the query threshold.",
        ),
        "**Cash conversion**",
    ]  # fmt: skip
    notes = [
        "- " + cash_line(r, rules, lambda v: _m(v, unit))
        for r in checks["cash_conversion"]
        if r["below"] or r["cash_conversion"] is None
    ]
    parts.append("\n".join(notes) or "No year's cash conversion is below the note level.")
    parts.append("**Receivable, inventory and payable days**")
    parts.append(
        table(
            ["Period", "Receivable days", "Inventory days", "Payable days"],
            [
                [_label(r["period"], stub)]
                + [_v(r[k]) for k in ("receivable_days", "inventory_days", "payable_days")]
                for r in checks["days"]
            ],
            "No statements are loaded for the engagement's years.",
        )
    )
    return "\n\n".join(parts)


def _v(value: Any) -> str:
    return "not known" if value is None else str(value)

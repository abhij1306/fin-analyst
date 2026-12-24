"""The engagement's Markdown tables and sections, from the data `fin.report.dd_data.collect`
read. Python only formats: every value was computed in SQL. Describes, never judges: no
recommendation, rating or verdict anywhere. Names are tokens.

Each table says where its figures come from (a view, or file + sheet!row); the sources appendix
lists
the rows behind the totals.
"""

from typing import Any

from fin.config import Display
from fin.diligence.stub import UNAUDITED
from fin.display import money
from fin.evidence import shown
from fin.output.escape import markdown_text
from fin.report.dd_data import nwc_missing
from fin.report.tables import MOST, cut_note, largest, latest, metric_text, sheet, table, view

RECON_TITLES = {
    "tb_vs_statements": "Trial balance vs audited statements",
    "sales_register_vs_gl": "Sales register vs books",
    "purchase_register_vs_gl": "Purchase register vs books",
    "gl_vs_tb": "Ledger Vouchers vs trial balance",
    "payroll_vs_gl": "Payroll vs books",
    "bank_vs_invoices": "Bank receipts vs invoices",
    "bank_vs_tb": "Bank statements vs trial balance",
    "bank_vs_ledger": "Bank lines vs bank ledger",
    "sales_register_vs_statements": "Sales register vs reported revenue",
    "purchase_register_vs_statements": "Purchase register vs reported purchases",
    "service_recast": "Service-period recast vs booked revenue",
}

DONE = ("closed", "withdrawn")


def _m(value: Any, unit: Display) -> str:
    return money(value, unit)


def _ratio(value: Any) -> str:
    return metric_text("ratio", value, None)


def _label(period: str, stub: str | None) -> str:
    return f"{period} ({UNAUDITED})" if period == stub else period


def basis_text(data: dict[str, Any]) -> str:
    """What the report rests on: the periods, the stub and its label, the scope, and the
    files the company does not have."""
    stub = data["stub"]
    line = (
        f"Engagement periods {', '.join(data['periods'])}; {data['scope']} statements for the "
        "audited years."
    )
    if stub:
        line += (
            f" The stub {stub} ({data['engagement']['stub_start']} to "
            f"{data['engagement']['stub_end']}) is {UNAUDITED}: it is shown on its own, never "
            "annualised, and is not in the audited base figures or growth."
        )
    if data["not_available"]:
        gaps = markdown_text("; ".join(data["not_available"]))
        line += f" The company does not have these files, as the user said: {gaps}."
    return line


def gates_table(data: dict[str, Any]) -> str:
    """The gate states, after the gates-off line when the data folder's gates were off."""
    states = table(
        ["Gate", "State when rendered", "Why"],
        [[f"{g['gate']} {g['title']}", g["state"], g["reason"] or ""] for g in data["gates"]],
        "No gates.",
    )
    note = data.get("gates_off")
    return f"**{markdown_text(note)}**\n\n{states}" if note else states


def ebitda_table(data: dict[str, Any], unit: Display) -> str:
    rows = [
        [
            r["period"],
            shown(_m(r["revenue"], unit), r["revenue_class"]),
            shown(_m(r["reported_ebitda"], unit), r["class"]),
            _m(r["accepted_adjustments"], unit),
            shown(_m(r["adjusted_ebitda"], unit), r["class"]),
            shown(_m(r["investor_ebitda"], unit), r["class"]),
            shown(_m(r["seller_ebitda"], unit), r["class"]),
            shown(_m(r["adjusted_revenue"], unit), r["revenue_class"]),
            shown(_ratio(r["reported_ebitda_margin"]), r["class"]),
            shown(_ratio(r["adjusted_ebitda_margin"]), r["class"]),
            shown(_m(r["proposed_investor_adjustments"], unit), "inference"),
            shown(_m(r["proposed_seller_adjustments"], unit), "inference"),
        ]
        for r in data["ebitda"]
    ]
    return table(
        ["Period", "Revenue", "Reported EBITDA", "Adjustments in both views",
         "Adjusted EBITDA, both views", "Investor view", "Seller view", "Adjusted revenue",
         "Reported margin", "Adjusted margin", "Proposed, not applied: investor view",
         "Proposed, not applied: seller view"],
        rows,
        "No periods in the engagement.",
    )  # fmt: skip


def bridge_table(data: dict[str, Any], unit: Display) -> str:
    rows = []
    bridge, more = largest(data["bridge"], "amount", sheet("Bridge"), MOST)
    for r in bridge:
        detail = r["description"]
        if r["kind"] == "adjustment":
            detail = f"{r['category']}: {r['description']} (adjustment #{r['adj_id']})"
        amount = shown(_m(r["amount"], unit), r["class"])
        rows.append([r["period"], str(r["step"]), detail, r["view"] or "", amount])
    return table(["Period", "Step", "Item", "View", "Amount"], rows, "No bridge.") + more


def adjustments_table(data: dict[str, Any], unit: Display) -> str:
    adjustments, more = largest(data["adjustments"], "amount", "`fin adjust list --full`")
    rows = [
        [
            f"#{a['adj_id']}",
            a["period"],
            a["status"] if a["status"] == "accepted" else f"{a['status']} (not applied)",
            a["category"],
            a["view"],
            _m(a["revenue_effect"], unit),
            _m(a["cost_effect"], unit),
            _m(a["amount"], unit),
            a["description"],
            "; ".join(
                x
                for x in (
                    f"query #{a['query_id']}" if a["query_id"] else "",
                    f"finding #{a['finding_id']}" if a["finding_id"] else "",
                    a["source_ref"] or "",
                )
                if x
            ),
            a["evidence_status"] or "",
        ]
        for a in adjustments
    ]
    return table(
        ["Id", "Period", "Status", "Category", "View", "Revenue effect", "Cost effect",
         "EBITDA effect", "Description", "Evidence", "Evidence status"],
        rows,
        "No adjustments are recorded.",
    ) + more  # fmt: skip


def other_income_table(data: dict[str, Any], unit: Display) -> str:
    return table(
        ["Period", "Other income (not in EBITDA)"],
        [
            [r["period"], shown(_m(r["value"], unit), r["class"])]
            for r in sorted(data["other_income"], key=lambda r: r["period"])
        ],
        "No other income is printed in the statements.",
    )


def revenue_table(data: dict[str, Any], unit: Display) -> str:
    rows = [
        [
            _label(r["period"], data["stub"]),
            *(
                shown(cell, r["class"])
                for cell in (
                    _m(r["sales_revenue"], unit),
                    _m(r["core_revenue"], unit),
                    _m(r["passthrough_revenue"], unit),
                    _ratio(r["passthrough_share"]),
                    _m(r["passthrough_linked_revenue"], unit),
                    _m(r["passthrough_unlinked_revenue"], unit),
                    _m(r["linked_purchase_cost"], unit),
                    _ratio(r["core_revenue_growth"]),
                )
            ),
        ]
        for r in data["revenue_split"]
    ]
    return table(
        ["Period", "Sales register", "Core", "Pass-through (project revenue)", "Pass-through share",
         "With a purchase line", "No purchase line", "Linked purchase cost", "Core growth"],
        rows,
        "No sales register is loaded.",
    )  # fmt: skip


def walk_table(data: dict[str, Any], unit: Display) -> str:
    rows = [
        [
            r["period"],
            *(
                shown(text, r["class"])
                for text in (
                    _m(r["ebitda"], unit),
                    _m(r["adjustments"], unit),
                    _m(r["adjusted_ebitda"], unit),
                    _m(r["non_cash_and_other"], unit),
                    _m(r["working_capital_change"], unit),
                    _m(r["taxes_paid"], unit),
                    _m(r["other_operating"], unit),
                    _m(r["cfo"], unit),
                    _m(r["capex"], unit),
                    _m(r["free_cash_flow"], unit),
                    _ratio(r["cash_conversion"]),
                    _ratio(r["adjusted_cash_conversion"]),
                )
            ),
        ]
        for r in data["walk"]
    ]
    return table(
        ["Period", "EBITDA", "Adjustments", "Adjusted EBITDA", "Non-cash and other",
         "Working capital change", "Taxes paid", "Other operating", "CFO", "Capex",
         "Free cash flow", "CFO / EBITDA", "CFO / adjusted EBITDA"],
        rows,
        "No cash flow statement is loaded.",
    )  # fmt: skip


def _nwc_cells(r: dict[str, Any], unit: Display) -> list[str]:
    cells = [
        _m(r["trade_receivables"], unit),
        _m(r["inventories"], unit),
        _m(r["other_current_assets"], unit),
        _m(r["trade_payables"], unit),
        _m(r["other_current_liabilities"], unit),
        _m(r["net_working_capital"], unit) + (f" ({note})" if (note := nwc_missing(r)) else ""),
    ]
    return [shown(cell, r["class"]) for cell in cells]


NWC_HEADERS = ["Trade receivables", "Inventories", "Other current assets", "Trade payables",
               "Other current liabilities", "Net working capital"]  # fmt: skip


def nwc_year_end_table(data: dict[str, Any], unit: Display) -> str:
    rows = [
        [_label(r["period"], data["stub"]), str(r["period_end"]), *_nwc_cells(r, unit),
         str(r["unmapped_ledgers"])]
        for r in data["nwc_year_end"]
    ]  # fmt: skip
    left_out = [
        f"{_label(r['period'], data['stub'])} {markdown_text(r['in_net_debt'])}"
        for r in data["nwc_year_end"]
        if r["in_net_debt"]
    ]
    shown_table = table(
        ["Period", "As at", *NWC_HEADERS, "Ledgers not mapped"],
        rows,
        "No trial balance is loaded.",
    )
    if not left_out:
        return shown_table
    return f"{shown_table}\n\nCounted in net debt, not in working capital: {'; '.join(left_out)}."


def nwc_monthly_table(data: dict[str, Any], unit: Display) -> str:
    months, more = latest(data["nwc_monthly"], view("nwc_monthly"))
    rows = [
        [r["period"], str(r["month_end"]), *_nwc_cells(r, unit), f"{r['ledgers_included']} in, "
         f"{r['ledgers_excluded']} out"]
        for r in months
    ]  # fmt: skip
    return (
        table(
            ["Period", "Month end", *NWC_HEADERS, "Ledgers"],
            rows,
            "No monthly view: it needs the previous year's trial balance and Ledger Vouchers whose "
            "movements tie to the trial balance.",
        )
        + more
    )


def nwc_excluded_table(data: dict[str, Any]) -> str:
    out = [r for r in data["nwc_ledgers"] if r["status"] == "excluded"]
    excluded, more = largest(out, "opening", view("nwc_monthly_ledgers"))
    return (
        table(
            ["Period", "Ledger", "Account", "Left out of the monthly view because"],
            [[r["period"], r["ledger"], r["account"], r["reason"]] for r in excluded],
            "Every working capital ledger is in the monthly view.",
        )
        + more
    )


def recon_table(data: dict[str, Any]) -> str:
    rows = [
        [
            RECON_TITLES.get(r["name"], r["name"]),
            _label(r["period"], data["stub"]),
            str(r["matched"]),
            str(r["differences"]),
            str(r["left_only"]),
            str(r["right_only"]),
            str(r["taxes"]),
            str(r["fx"]),
            str(r["not_reconciled"] + r["unmapped_lines"]),
            f"{r['in_query']} of {r['needs_query']}",
            f"run {r['recon_id']}",
        ]
        for r in data["recon"]
    ]
    return table(
        ["Reconciliation", "Period", "Matched", "Differences", "Left only", "Right only",
         "GST or TDS", "FX", "Not compared", "Lines in a query", "Source"],
        rows,
        "No reconciliation has run.",
        view("recon_runs"),
    )  # fmt: skip


def queries_table(data: dict[str, Any], unit: Display) -> str:
    """The queries still open, the largest amounts first to stay, and how many are done."""
    waiting = [q for q in data["queries"] if q["status"] not in DONE]
    queries, more = largest(waiting, "amount", "`fin query list --full`")
    text = table(
        ["Query", "Period", "Status", "Amount at issue", "Question"],
        [
            [f"#{q['query_id']}", q["period"] or "", q["status"], _m(q["amount"], unit),
             q["question"]]
            for q in queries
        ],
        "No query is open.",
    )  # fmt: skip
    done = len(data["queries"]) - len(waiting)
    closed = f"\n\nClosed or withdrawn: {done} (`fin query list --full`)." if done else ""
    return text + more + closed


def collections_table(data: dict[str, Any], unit: Display) -> str:
    rows = [
        [
            _label(r["period"], data["stub"]),
            str(r["as_of"]),
            _m(r["invoiced_inr"], unit),
            _m(r["received_inr"], unit),
            _m(r["partly_paid_inr"], unit),
            _m(r["on_account_inr"], unit),
            _m(r["open_inr"], unit),
            _m(r["balance_sheet_inr"], unit),
            _m(r["difference_inr"], unit),
            _m(r["not_due_inr"], unit),
            _m(r["overdue_1_30_inr"], unit),
            _m(r["overdue_31_60_inr"], unit),
            _m(r["overdue_61_90_inr"], unit),
            _m(r["overdue_over_90_inr"], unit),
        ]
        for r in data["collections"]
    ]
    return table(
        ["Period", "Aged at", "Invoiced", "Received", "Partly paid", "Received on account", "Open",
         "Balance sheet", "Difference", "Not yet due",
         "Overdue 1-30 days", "31-60", "61-90", "Over 90"],
        rows,
        "No sales register is loaded.",
    )  # fmt: skip


def collections_customers_table(data: dict[str, Any], unit: Display) -> str:
    customers, more = largest(
        data["collections_by_customer"], "open_inr", view("customer_collections")
    )
    rows = [
        [
            r["period"],
            r["customer"],
            _m(r["invoiced_inr"], unit),
            _m(r["received_inr"], unit),
            _m(r["partly_paid_inr"], unit),
            _m(r["on_account_inr"], unit),
            _m(r["open_inr"], unit),
            "n/a" if r["collection_days"] is None else f"{r['collection_days']} days",
        ]
        for r in customers
    ]
    return (
        table(
            [
                "Period",
                "Customer",
                "Invoiced",
                "Received",
                "Partly paid",
                "Received on account",
                "Open",
                "Days to collect",
            ],
            rows,
            "No bank statement is matched to invoices.",
        )
        + more
    )


def stub_table(data: dict[str, Any], unit: Display) -> str:
    figures, more = largest(data["stub_figures"], "value", view("stub_figures"), MOST)
    rows = [
        [
            r["statement"] or "",
            r["account"] or "not mapped",
            shown(_m(r["value"], unit), "management"),
            str(r["ledgers"]),
        ]
        for r in figures
    ]
    return (
        table(
            ["Statement", "Account", f"{UNAUDITED} (as filed)", "Ledgers"],
            rows,
            "The engagement has no stub, or its trial balance is not loaded.",
        )
        + more
    )


def mappings_text(data: dict[str, Any]) -> str:
    rows = data["ledgers_not_confirmed"]
    text = (
        "Ledgers not confirmed to an account: "
        + ", ".join(f"{r['ledgers']} {r['status']}" for r in rows)
        + ". Their balances are left out of every figure by account."
        if rows
        else "Every ledger is confirmed to an account."
    )
    if data["facts_not_confirmed"]:
        text += (
            f" Statement figures not confirmed to an account: {data['facts_not_confirmed']}; "
            "they are left out of every metric."
        )
    return text


def recast_section(data: dict[str, Any], unit: Display) -> str:
    """The revenue recast (D6): per period the register's revenue recognised under the rule
    `revenue_timing` (named in each period line, with its source) against what was booked by
    invoice date, by month, the invoices with no usable service dates, and the contracts Claude
    read (evidence only, never the schedule). Empty without a run."""
    if not data["recast"]:
        return ""
    every = view("recon_items")
    by_level: dict[str, list[dict[str, Any]]] = {"month": [], "undated": []}
    for r in data["recast"]:
        by_level.setdefault("undated" if r["kind"] == "undated" else r["level"], []).append(r)
    in_months, more_months = largest(by_level["month"], "difference", every)
    without_dates = by_level["undated"]
    more_undated = (
        cut_note(f"The largest {len(without_dates)}", without_dates[0]["alike"], every)
        if without_dates and without_dates[0]["alike"] > len(without_dates)
        else ""
    )
    read, more_contracts = largest(data["contracts"], "value", view("contracts"))
    periods = table(
        ["Period", "Recast", "Booked (by invoice date)", "Difference (revenue effect)",
         "Rule and source"],
        [
            [r["period"], _m(r["recast"], unit), _m(r["booked"], unit), _m(r["difference"], unit),
             f"{r['note'] or ''}; run {r['recon_id']}"]
            for r in data["recast"]
            if r["level"] == "period"
        ],
        "No recast has run.",
    )  # fmt: skip
    months = table(
        ["Period", "Month", "Recast", "Booked", "Difference"],
        [
            [
                r["period"],
                r["key"],
                _m(r["recast"], unit),
                _m(r["booked"], unit),
                _m(r["difference"], unit),
            ]
            for r in in_months
        ],
        "No months.",
    )
    undated = table(
        ["Period", "Invoice", "Amount", "Note", "Source"],
        [
            [r["period"], r["key"], _m(r["recast"], unit), r["note"] or "", r["left_source"] or ""]
            for r in without_dates
        ],
        "No invoice listed.",
    )
    contracts = table(
        ["Customer", "Invoice", "Start", "End", "Value", "Billing terms", "Read from"],
        [
            [c["customer"], c["invoice_no"] or "", str(c["start_date"]), str(c["end_date"]),
             _m(c["value"], unit), c["billing_terms"] or "", f"{c['file_name']} page {c['page']}"]
            for c in read
        ],
        "No contracts were read.",
    )  # fmt: skip
    return "\n\n".join(
        [
            "### Recast by period\n\n" + periods,
            "### Recast by month\n\n" + months + more_months,
            "### Invoices with no usable service dates\n\n" + undated + more_undated,
            "### Contracts read (evidence only)\n\n" + contracts + more_contracts,
        ]
    )


def sources_appendix(data: dict[str, Any], unit: Display) -> str:
    """The rows behind the engagement's totals: register sheets, pass-through lines and the
    trial balance rows of the working capital."""
    linked, more_linked = largest(
        data["passthrough_lines"], "amount_inr", view("passthrough_lines")
    )
    balances, more_balances = largest(
        data["nwc_year_end_lines"], "balance", view("nwc_year_end_lines")
    )
    opened, more_opened = largest(data["nwc_ledgers"], "opening", view("nwc_monthly_ledgers"))
    registers = table(
        ["Period", "File", "Sheet", "Sales lines", "Amount in Rs (before GST)"],
        [
            [r["period"], r["file_name"], r["sheet"], str(r["lines"]), _m(r["amount_inr"], unit)]
            for r in data["register_sources"]
        ],
        "No sales register.",
    )
    passthrough = table(
        [
            "Period",
            "Customer",
            "Invoice",
            "Amount",
            "Link",
            "Sales row",
            "Purchase",
            "Purchase row",
        ],
        [
            [
                r["period"],
                r["customer"],
                r["invoice_no"],
                _m(r["amount_inr"], unit),
                r["link"],
                f"{r['sales_file']} {r['sales_sheet']}!{r['sales_row']}",
                ""
                if r["purchase_invoice_no"] is None
                else (
                    f"{r['vendor']} {r['purchase_invoice_no']} {_m(r['purchase_amount_inr'], unit)}"
                ),
                ""
                if r["purchase_file"] is None
                else (f"{r['purchase_file']} {r['purchase_sheet']}!{r['purchase_row']}"),
            ]
            for r in linked
        ],
        "No pass-through customers are recorded.",
    )
    ledgers = table(
        ["Period", "Account", "Ledger", "Balance", "Trial balance row"],
        [
            [
                _label(r["period"], data["stub"]),
                r["account"],
                r["ledger"] + (" (in net debt, not counted here)" if r["in_net_debt"] else ""),
                _m(r["balance"], unit),
                f"{r['file_name']} {r['sheet']}!{r['row']}",
            ]
            for r in balances
        ],
        "No working capital ledgers.",
    )
    openings = table(
        [
            "Period",
            "Ledger",
            "Included",
            "Opening (previous trial balance)",
            "Opening row",
            "Movements from",
        ],
        [
            [
                r["period"],
                r["ledger"],
                r["status"],
                _m(r["opening"], unit),
                r["opening_source"] or "not in the previous trial balance",
                r["ledger_vouchers_file"],
            ]
            for r in opened
        ],
        "No monthly working capital.",
    )
    return "\n\n".join(
        [
            "### Sales register lines behind revenue\n\n" + registers,
            "### Pass-through lines and the purchase behind each\n\n" + passthrough + more_linked,
            "### Working capital: trial balance rows\n\n" + ledgers + more_balances,
            "### Working capital by month: openings and movements\n\n" + openings + more_opened,
        ]
    )

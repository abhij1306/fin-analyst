"""fin.diligence.bridge.format_bridge: the text of `fin engagement bridge`."""

from datetime import datetime
from decimal import Decimal

from fin.config import Display
from fin.diligence.bridge import _bridge_block, format_bridge

D = Decimal


def test_lines_without_a_value_name_their_missing_inputs() -> None:
    walk = {
        "period": "FY26",
        "scope": "consolidated",
        "ebitda": D("1500000.00"),
        "non_cash_and_other": D("-20000.00"),
        "working_capital_change": None,
        "taxes_paid": D("-300000.00"),
        "other_operating": None,
        "cfo": D("900000.00"),
        "capex": None,
        "free_cash_flow": None,
        "cash_conversion": D("0.600000"),
        "adjusted_cash_conversion": D("0.562500"),
        "cf_op_profit_before_wc": D("1480000.00"),
        "cf_cash_generated": None,
        "cf_taxes_paid": D("-300000.00"),
    }
    result = {
        "company": "acme",
        "display": {"unit": "rupees", "decimals": 2, "negatives": "minus", "unit_label": "₹"},
        "engagement": {
            "engagement_id": 4,
            "status": "open",
            "periods": "FY26",
            "opened_at": datetime(2026, 11, 9),
            "closed_at": None,
        },
        "adjusted_ebitda": [
            {"period": "FY26", "scope": "consolidated", "proposed_count": 0,
             "accepted_revenue_effect": D("0.00"),
             "reported_ebitda": D("1500000.00")},
        ],
        "bridge": [
            {"period": "FY26", "scope": "consolidated", "kind": "reported", "adj_id": None,
             "category": None, "description": "Reported EBITDA", "amount": D("1500000.00")},
            {"period": "FY26", "scope": "consolidated", "kind": "adjustment", "adj_id": 9,
             "view": "both",
             "from_account": None, "account": None, "moved_amount": None,
             "category": "run_rate", "description": "New plant", "amount": D("100000.00")},
            {"period": "FY26", "scope": "consolidated", "kind": "investor", "adj_id": None,
             "category": None, "description": "Adjusted EBITDA, investor view",
             "amount": D("1600000.00")},
            {"period": "FY26", "scope": "consolidated", "kind": "seller", "adj_id": None,
             "category": None, "description": "Adjusted EBITDA, seller view",
             "amount": D("1600000.00")},
        ],
        "walk": [walk],
        "not_computed": [],
        "evidence": {9: "withdrawn"},
    }  # fmt: skip

    lines = [" ".join(line.split()) for line in format_bridge(result).splitlines()]

    assert lines == [
        "acme: engagement #4 open: periods FY26, opened 2026-11-09",
        "",
        "acme consolidated FY26: EBITDA bridge (₹)",
        "Reported EBITDA 1,500,000.00",
        "#9 run_rate (both): New plant [evidence withdrawn] 100,000.00",
        "Adjusted EBITDA, investor view 1,600,000.00",
        "Adjusted EBITDA, seller view 1,600,000.00",
        "acme consolidated FY26: EBITDA to cash (₹)",
        "EBITDA 1,500,000.00",
        "Non-cash and other items -20,000.00",
        "Working capital change n/a (missing: cf_cash_generated)",
        "Taxes paid -300,000.00",
        "Other operating items n/a (missing: cf_cash_generated)",
        "Cash from operations 900,000.00",
        "Capex n/a (missing: cf_capex)",
        "Free cash flow n/a (missing: cf_capex)",
        "Cash conversion (CFO / EBITDA) 60.00%",
        "Adjusted cash conversion (CFO / adjusted EBITDA) 56.25%",
    ]


def test_a_bridge_without_reported_ebitda_names_the_missing_input() -> None:
    message = (
        "EBITDA not computed for FY24 standalone: no finance_cost for FY24. Load a document that "
        "has it, or state it (`fin fact state acme --account finance_cost --period FY24 --scope "
        "standalone --value 0 --reason ...` for a nil)"
    )
    result = {
        "company": "acme",
        "display": {"unit": "rupees", "decimals": 2, "negatives": "minus", "unit_label": "₹"},
        "engagement": {"engagement_id": 1, "status": "open", "periods": "FY24",
                       "opened_at": datetime(2026, 11, 9), "closed_at": None},
        "adjusted_ebitda": [{"period": "FY24", "scope": "standalone", "proposed_count": 0,
                             "accepted_revenue_effect": D("0.00"), "reported_ebitda": None}],
        "bridge": [{"period": "FY24", "scope": "standalone", "kind": "reported", "adj_id": None,
                    "category": None, "description": "Reported EBITDA", "amount": None}],
        "walk": [{"period": "FY24", "scope": "standalone"}
                 | dict.fromkeys(["ebitda", "non_cash_and_other", "working_capital_change",
                                  "taxes_paid", "other_operating", "cfo", "capex",
                                  "free_cash_flow", "cash_conversion",
                                  "adjusted_cash_conversion", "cf_op_profit_before_wc",
                                  "cf_cash_generated", "cf_taxes_paid"])],
        "not_computed": [{"metric": "ebitda", "period": "FY24", "scope": "standalone",
                          "message": message}],
        "evidence": {},
    }  # fmt: skip

    lines = format_bridge(result).splitlines()

    assert lines[2:] == [
        "no EBITDA, cash flow or adjustment for: standalone FY24",
        f"  {message}",
    ]


def test_a_reclassification_names_the_amount_it_moves_in_the_display_unit() -> None:
    summary = {
        "period": "FY26",
        "scope": "standalone",
        "reported_ebitda": D("9000000"),
        "accepted_revenue_effect": D("0"),
        "proposed_count": 0,
    }
    step = {
        "period": "FY26",
        "scope": "standalone",
        "kind": "adjustment",
        "view": "seller",
        "adj_id": 4,
        "category": "reclassification",
        "description": "Freight",
        "from_account": "other_expenses",
        "account": "cost_of_materials",
        "moved_amount": D("2500000"),
        "amount": D("0"),
    }
    result = {
        "company": "acme",
        "display": {"unit": "millions", "decimals": 1, "negatives": "brackets",
                    "unit_label": "INR Mn"},
        "engagement": {"engagement_id": 1, "status": "open", "periods": "FY26",
                       "opened_at": datetime(2026, 11, 9), "closed_at": None},
        "adjusted_ebitda": [summary],
        "bridge": [step],
        "walk": [{"period": "FY26", "scope": "standalone"}
                 | dict.fromkeys(["ebitda", "non_cash_and_other", "working_capital_change",
                                  "taxes_paid", "other_operating", "cfo", "capex",
                                  "free_cash_flow", "cash_conversion",
                                  "adjusted_cash_conversion", "cf_op_profit_before_wc",
                                  "cf_cash_generated", "cf_taxes_paid"])],
        "not_computed": [],
        "evidence": {4: "live"},
    }  # fmt: skip

    [line] = [t for t in format_bridge(result).splitlines() if "#4 reclassification" in t]

    assert "(other_expenses to cost_of_materials, moves 2.5 INR Mn)" in line


def test_a_bridge_with_no_adjustment_keeps_the_note_of_reported_ebitda() -> None:
    summary = {"period": "FY24", "scope": "standalone", "proposed_count": 0,
               "accepted_revenue_effect": D(0), "reported_ebitda": D(5),
               "ebitda_note": "FY24 is restated"}  # fmt: skip
    steps = [{"kind": "reported"}, {"kind": "investor"}, {"kind": "seller"}]

    lines = _bridge_block("acme", Display("rupees", 2, "minus", "₹"), summary, steps, {})

    assert "no adjustment accepted" in lines[2]
    assert lines[3:] == ["    FY24 is restated"]

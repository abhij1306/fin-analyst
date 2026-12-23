"""The report's tables, from data shaped as `fin.report.data.collect` returns it: key-metric tables
show a metric only the other scope or a peer has (definitions come from `metric_info`), facts show
in their account's unit with every line of a sum, printed subtotals stay, and missing data covers
quarters."""

import re
from decimal import Decimal
from html import unescape
from typing import Any

from fin.config import Display
from fin.playbook.rules_analysis import KEY_METRICS_DEFAULT, QUARTER_METRICS_DEFAULT
from fin.report.document import substitute
from fin.report.page import page
from fin.report.tables import (
    MOST,
    coverage_tables,
    facts_table,
    largest,
    peers_table,
    statements_tables,
    summary_tables,
    table,
)

METRIC_INFO = {
    "roce": {"metric": "roce", "label": "ROCE", "unit": "ratio", "times": False},
    "revenue_growth": {
        "metric": "revenue_growth",
        "label": "Revenue growth",
        "unit": "ratio",
        "times": False,
    },
}


CRORES = Display("crores", 2, "minus", "Cr")
LAKHS = Display("lakhs", 2, "minus", "lakh")


def data() -> dict[str, Any]:
    return {
        "scope": "consolidated",
        "metrics": {},
        "notes": {},
        "definitions": [],
        "metric_info": METRIC_INFO,
        "shown": {"years": 5, "quarters": 5},
        "rules": [],
        "key_rows": [
            ("fact", item[5:]) if item.startswith("fact:") else ("metric", item)
            for item in KEY_METRICS_DEFAULT
        ],
        "quarter_rows": list(QUARTER_METRICS_DEFAULT),
        "fact_units": {"revenue": "rupees", "pat": "rupees", "eps": "rupees_per_share"},
    }


def test_a_summary_fact_the_rule_names_has_a_label_and_its_unit() -> None:
    report = data()
    report["summary"] = {
        "consolidated": {
            "years": ["FY25"],
            "rows": [["fact", "eps", {"FY25": Decimal("12.5")}]],
            "notes": {},
        }
    }

    expected = "**Consolidated**\n\n|  | FY25 |\n|---|---|\n| Eps | ₹12.50 |"
    assert summary_tables(report, CRORES) == expected


def test_summary_shows_a_metric_only_the_other_scope_has() -> None:
    report = data()
    report["summary"] = {
        "standalone": {
            "years": ["FY25"],
            "rows": [["metric", "roce", {"FY25": Decimal("0.2")}]],
            "notes": {"roce": {"FY25": "annualised: the year is 15 months", "FY20": "not shown"}},
        }
    }

    assert (
        summary_tables(report, CRORES)
        == "**Standalone**\n\n|  | FY25 |\n|---|---|\n| ROCE | 20.0% |"
        "\n\nROCE FY25: annualised: the year is 15 months."
    )


def fact(account: str, period: str, value: str, unit: str, source: str) -> dict[str, Any]:
    return {
        "scope": "standalone",
        "account": account,
        "period": period,
        "value": Decimal(value),
        "unit": unit,
        "file_name": "ar25.pdf",
        "source_ref": source,
    }


EPS = fact("eps_basic", "FY25", "12.34", "rupees_per_share", "page 2")
PAYABLES = fact("trade_payables", "FY26-Q1", "15000000", "rupees", "sum of 2: page 1; page 1")


def test_appendix_shows_eps_unscaled_and_every_line_of_a_sum() -> None:
    report = data() | {"appendix": [EPS, PAYABLES]}

    assert facts_table(report["appendix"], CRORES) == (
        "| Scope | Account | Period | Value | File | Source |\n|---|---|---|---|---|---|\n"
        "| standalone | eps_basic | FY25 | ₹12.34 | ar25.pdf | page 2 |\n"
        "| standalone | trade_payables | FY26-Q1 | 1.50 Cr | ar25.pdf "
        "| sum of 2: page 1; page 1 |"
    )


def test_a_fact_reference_to_eps_is_in_rupees_per_share() -> None:
    report = {"statements": data() | {"periods": ["FY25"], "facts": [EPS]}, "engagement": None}

    text, _ = substitute("EPS was {{fact:eps_basic:FY25}}.", report, CRORES)

    assert text == "EPS was ₹12.34."


def test_a_printed_subtotal_its_lines_do_not_explain_is_kept_and_marked() -> None:
    line = {"statement": "balance_sheet", "line_no": 20, "label": "Total non-current assets"}
    report = data() | {
        "years": ["FY24", "FY25"],
        "statements": [
            line | {"period": "FY24", "value": Decimal("5000000"), "complete": True},
            line | {"period": "FY25", "value": Decimal("6500000"), "complete": False},
        ],
    }

    assert statements_tables(report, LAKHS) == (
        "### Balance sheet\n\n|  | FY24 | FY25 |\n|---|---|---|\n"
        "| Total non-current assets | 50.00 lakh | 65.00 lakh † |\n\n"
        "† As printed; the lines under it that are mapped do not add up to it (some are not "
        "mapped, or not printed). `fin statements` shows what the lines explain."
    )


def test_missing_data_lists_a_quarter() -> None:
    report = data() | {
        "coverage": [],
        "stated": [],
        "corrected": [],
        "unread": [],
        "unconfirmed": [],
        "missing": [
            {
                "scope": "standalone",
                "period": "FY25-Q2",
                "metric": "roce",
                "missing_inputs": "revenue (FY24-Q3)",
            }
        ],
    }

    assert coverage_tables(report)["missing"] == (
        "| Scope | Period | Metric | Missing inputs |\n|---|---|---|---|\n"
        "| standalone | FY25-Q2 | ROCE | revenue (FY24-Q3) |"
    )


def test_peers_show_a_metric_only_a_peer_has() -> None:
    report = data()
    report["peers"] = {
        "year": "FY25",
        "companies": ["acme", "kestrel"],
        "rows": {
            "acme": [],
            "kestrel": [["metric", "revenue_growth", {"FY25": Decimal("0.1")}]],
        },
    }

    assert peers_table(report, CRORES) == (
        "Fiscal year FY25, consolidated.\n\n"
        "|  | acme | kestrel |\n|---|---|---|\n| Revenue growth | n/a | 10.0% |"
    )


def test_a_long_table_shows_its_largest_rows_and_says_where_the_rest_are() -> None:
    rows = [{"no": n, "amount": Decimal(n if n % 2 else -n)} for n in range(1, 101)]

    kept, note = largest(rows, "amount", "`fin sql`, the_view")

    assert [r["no"] for r in kept] == list(range(81, 101))
    assert note == "\n\nThe largest 20 of 100 rows. Every row: `fin sql`, the_view."
    assert largest(rows[:20], "amount", "x") == (rows[:20], "")
    whole = table(["No"], [[str(r["no"])] for r in rows], "")
    assert whole.count("\n|") == MOST + 1
    assert whole.endswith(f"The first {MOST} of 100 rows. Every row: `fin sql`.")


def test_text_from_a_document_is_shown_as_it_is() -> None:
    names = ["GST @18%", "A*B*C", "<script>alert(1)</script>", "x|y", "a_b_c &amp; `d` [e](f)"]

    html = page("t", table(["Name"], [[name] for name in names], ""))

    cells = [unescape(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", html)]
    assert cells == names
    assert "<script" not in html

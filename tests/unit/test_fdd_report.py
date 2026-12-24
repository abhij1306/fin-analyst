"""FDD findings (fin.fdd.findings) and the report's FDD parts (docs/product.md F8) on the synthetic
engagement of tests/qoe_fixtures.py: amounts only from linked evidence, only the user's final
findings in the report, the narrative lint (typed numbers, valuation and buy/don't-buy language) and
the sections that say what is not loaded."""

import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import (
    FddFindingInvalid,
    FddFindingUnknown,
    NarrativeHasTypedNumbers,
    NarrativeJudges,
)
from fin.config import Display
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.mask import PREFIX
from fin.fdd import findings
from fin.paths import company_db_path
from fin.report import facts, fdd_tables
from fin.report.document import build, narrative_facts, stub
from fin.report.fdd_tables import (
    coverage_table,
    gst_returns_table,
    key_findings,
    related_table,
    tax_table,
    walkthroughs_table,
)
from fin.report.lint import TOKEN, judging_lines, lint
from fin.report.make import collect
from fin.report.sections import FIXED
from tests.helpers import run
from tests.qoe_fixtures import build_root

FINDING = {
    "area": "qoe",
    "title": "One-off legal fees added back",
    "observation": "Legal fees for a settled dispute are booked in other expenses.",
    "implication": "Adjusted EBITDA depends on the fees not recurring.",
    "impact_type": "ebitda",
    "severity": "high",
    "deal_consideration": "spa_protection",
    "evidence": "Notes to accounts p. 12; adjustment #1",
    "adj_id": 1,
}
NARRATIVE = """
## Findings

One high severity finding on the legal fees; it calls for SPA protection.

## Net debt and debt-like items

Net debt at the stub end was {{figure:net_debt:FY26-H1}}.

## Adjusted EBITDA

Adjusted EBITDA {{figure:adjusted_ebitda:FY25}}.
"""

MATTERS = ("summary", "findings", "ebitda", "net_debt", "queries", "revenue", "nwc", "forensic")
RUPEES = Display("rupees", 2, "minus", "INR")


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_root(tmp_path_factory.mktemp("fdd-report"))


def propose(root: Path, **changes: Any) -> dict[str, Any]:
    return findings.propose(run(root), "acme", {**FINDING, **changes})


def in_report(root: Path, drafts: bool = False) -> list[int]:
    """The ids the report reads (`findings.collect`; the whole report data takes long to read)."""
    with connect(company_db_path(root, "acme")) as con:
        return [r["finding_id"] for r in findings.collect(con, 1, drafts)]


def test_the_amount_comes_only_from_the_linked_evidence(root: Path) -> None:
    adjusted = propose(root)
    queried = propose(root, adj_id=None, query_id=1, severity="medium", area="working_capital")
    bare = propose(root, adj_id=None, severity="low", deal_consideration="none")

    assert (adjusted["amount"], adjusted["amount_source"]) == (100000, "adjustment #1 (accepted)")
    on_revenue = propose(root, impact_type="revenue")
    assert (on_revenue["amount"], on_revenue["amount_source"]) == (
        None,
        "adjustment #1 revenue effect (accepted)",
    )
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE adjustments SET revenue_effect = -500000, cost_effect = -600000 "
            "WHERE adj_id = 1"
        )
        found = con.execute(
            "SELECT impact_type, amount FROM fdd_finding_rows WHERE adj_id = 1 ORDER BY finding_id"
        ).fetchall()
    assert found == [("ebitda", 100000), ("revenue", -500000)]
    findings.set_status(run(root), "acme", [on_revenue["finding_id"]], "dropped")
    assert (queried["amount"], queried["amount_source"]) == (150000, "query #1")
    assert queried["management_response"] is None
    assert queried["query_status"] == "approved"
    assert (bare["amount"], bare["amount_source"]) == (None, None)
    assert adjusted["status"] == "draft"
    listed = findings.list_findings(run(root), "acme")
    assert [r["severity"] for r in listed] == ["high", "medium", "low"]
    assert "no answer yet (approved)" in findings.format_finding(queried)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"observation": "Fees of 12 lakh were added back."}, "typed number"),
        ({"implication": "The enterprise value should be lower."}, "valuation"),
        ({"title": "Do not buy"}, "buy"),
        ({"implication": "A buy\nrecommendation follows."}, "buy recommendation"),
        ({"severity": "critical"}, "severity 'critical'"),
        ({"evidence": " "}, "give the evidence"),
        ({"netdebt_item_id": 1}, "at most one"),
        ({"adj_id": 99}, "adjustments has no #99"),
        ({"adj_id": None, "recon_id": 99}, "recon_runs has no #99"),
    ],
)
def test_a_finding_at_fault_is_e970_and_nothing_is_stored(
    root: Path, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(FddFindingInvalid, match=message):
        propose(root, **changes)
    assert findings.list_findings(run(root), "acme", every=True) == []


def test_only_the_user_s_final_findings_reach_the_report(root: Path) -> None:
    first = propose(root)["finding_id"]
    second = propose(root, severity="low", title="Minor cut-off item", adj_id=2)["finding_id"]
    third = propose(root, adj_id=None, title="Dropped idea")["finding_id"]

    assert in_report(root) == []
    findings.set_status(run(root), "acme", [first], "final")
    findings.set_status(run(root), "acme", [third], "dropped")
    updated = findings.update(run(root), "acme", second, {"recon_id": 1})

    assert updated["adj_id"] is None
    assert updated["amount_source"].startswith("reconciliation")
    assert in_report(root) == [first]
    assert in_report(root, drafts=True) == [first, second]
    with pytest.raises(FddFindingUnknown, match="must be draft"):
        findings.update(run(root), "acme", first, {"title": "Changed"})
    with pytest.raises(FddFindingUnknown, match="must be draft"):
        findings.set_status(run(root), "acme", [third], "final")
    with pytest.raises(FddFindingUnknown, match="not in the open engagement"):
        findings.set_status(run(root), "acme", [99], "dropped")
    findings.set_status(run(root), "acme", [first], "draft")
    assert in_report(root) == []


def test_a_final_finding_shows_what_was_signed_off_and_flags_later_changes(root: Path) -> None:
    signed = propose(root, query_id=1)["finding_id"]
    findings.set_status(run(root), "acme", [signed], "final")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE adjustments SET status = 'rejected' WHERE adj_id = 1")
        con.execute("UPDATE accountant_queries SET status = 'withdrawn' WHERE query_id = 1")

    [row] = findings.list_findings(run(root), "acme")

    assert (row["amount"], row["amount_source"]) == (100000, "adjustment #1 (accepted)")
    assert row["changed_since_final"]
    assert row["link_status"] == "rejected"
    assert row["link_flag"] == "linked adjustment #1 is rejected"
    text = findings.format_finding(row)
    assert "FLAG: changed since final: now" in text
    assert "adjustment #1 (rejected)" in text
    assert "**Flag**: linked adjustment #1 is rejected" in key_findings(
        {"fdd_findings": [row], "drafts": False}, RUPEES
    )
    [back] = findings.set_status(run(root), "acme", [signed], "draft")
    assert back["amount_source"] == "adjustment #1 (rejected)"
    assert back["final_amount"] is None
    assert not back["changed_since_final"]


def test_a_withdrawn_query_is_flagged(root: Path) -> None:
    queried = propose(root, adj_id=None, query_id=1)["finding_id"]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE accountant_queries SET status = 'withdrawn' WHERE query_id = 1")
    [row] = findings.list_findings(run(root), "acme")
    assert row["finding_id"] == queried
    assert findings.flags(row) == ["linked query #1 is withdrawn"]


@pytest.fixture(scope="module")
def report_data(template: Path, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One final and one draft finding, read once with --drafts (the report data takes long)."""
    root = Path(shutil.copytree(template, tmp_path_factory.mktemp("fdd-data") / "data"))
    findings.set_status(run(root), "acme", [propose(root)["finding_id"]], "final")
    propose(root, adj_id=2, severity="low", title="Minor cut-off item")
    return collect(root, "acme", "standalone", drafts=True)


def test_the_report_has_the_findings_by_severity_and_every_section(
    report_data: dict[str, Any],
) -> None:
    lint(NARRATIVE, "n")
    text, _ = build("acme", "standalone", RUPEES, NARRATIVE, report_data)

    assert "{{" not in text
    assert "# acme: findings" in text
    assert text.index("### High severity") < text.index("### Low severity")
    assert "#### One-off legal fees added back (finding #1) [final]" in text
    assert "#### Minor cut-off item (finding #2) [draft]" in text
    assert "**Draft copy**" in text
    assert "amount: 100,000.00 INR (management) (adjustment #1 (accepted))" in text
    assert "amount: 40,000.00 INR (inference) (adjustment #2 (proposed))" in text
    assert "Deal consideration: SPA indemnity or warranty" in text
    assert "Management response: no query raised" in text
    assert "Adjusted EBITDA 1,600,000.00 INR (management)." in text
    order = [text.index(f"\n## {FIXED[key]}\n") for key in MATTERS]
    assert order == sorted(order)
    assert "Not loaded: no sample drawn" in text
    assert "Not loaded: no notes or notices read" in text
    assert "Not done: an actuarial valuation" in text


def test_the_fdd_stub_names_its_sections_and_figures(report_data: dict[str, Any]) -> None:
    text = stub("acme", "standalone", RUPEES, report_data)
    assert "## Net debt and debt-like items" in text
    said = "\n".join(narrative_facts(report_data, RUPEES))
    assert "figure:adjusted_ebitda" in said
    [first] = [line for line in said.splitlines() if "amount 100,000.00 INR (management)" in line]
    finding = report_data["engagement"]["fdd_findings"][0]
    assert finding["observation"] in said
    assert finding["evidence"] in first
    assert "no buy\n  or don't-buy language" in text


@pytest.mark.parametrize(
    "line",
    [
        "The equity value is lower than the price.",
        "We rate it an attractive investment.",
        "An EV/EBITDA multiple applies.",
        "The buyer should not acquire the company.",
        "On balance we would buy.",
        "The business looks overvalued.",
        "We recommend buying the company.",
    ],
)
def test_valuation_rating_and_buy_language_is_e972(line: str) -> None:
    with pytest.raises(NarrativeJudges, match="line 3"):
        lint(f"## Findings\n\n{line}\n", "n")


def test_stored_text_is_escaped_in_the_report() -> None:
    row = {**FINDING, "finding_id": 7, "status": "final", "amount": None, "query_id": None,
           "observation": "<script>alert(1)</script> found", "class": "inference",
           "class_basis": "proposed by Claude"}  # fmt: skip
    text = key_findings({"fdd_findings": [row], "drafts": False}, RUPEES)
    assert "<script>" not in text
    assert "\\<script\\>" in text


def test_tokens_are_names_not_typed_numbers(root: Path) -> None:
    row = propose(root, observation="CUST-0001 and VEND-0012 have no contract on file.")
    assert row["observation"].startswith("CUST-0001")
    lint("## Revenue, contracts and visibility\n\nVEND-0002 has no contract.\n", "n")
    assert set(PREFIX.values()) <= set(TOKEN[TOKEN.index("(?:") + 3 : TOKEN.index(")")].split("|"))


def test_fdd_words_that_are_not_judging_pass() -> None:
    text = (
        "The buyer may seek an SPA indemnity. A share buy-back was approved. Investments are at "
        "fair value. No actuarial valuation was done. Severity is high; this is a price point."
    )
    assert judging_lines(text) == []
    with pytest.raises(NarrativeHasTypedNumbers):
        lint("## Tax\n\nTax rose 12%.\n", "n")


def test_collected_data_that_was_not_shown_is_in_the_tables() -> None:
    """Pricing, loans, deferred tax movement, MAT credit, GST totals, contract terms and the
    walkthrough exception lines each reach a table (M5 of the FDD review)."""
    cover = {"party_kind": "customer", "rank": 1, "counterparty": "CUST-0001", "amount_inr": 5,
             "contract_on_file": True, "expires_within_12m": False, "change_of_control": False,
             "auto_renew": True, "lock_in_left_months": 5, "notice_days": 90,
             "file_name": "c.pdf", "page": 2}  # fmt: skip
    text = coverage_table({"coverage": [cover]}, RUPEES)
    assert "Lock-in left" in text
    assert "5 months" in text
    assert "90 days" in text
    assert (
        coverage_table({"coverage": [{**cover, "notice_days": None}]}, RUPEES).count("not read")
        == 1
    )

    walk = {"sample_id": 1, "kind": "sales", "period": "FY25", "lines": 3, "lines_walked": 3,
            "checks_passed": 4, "exceptions": 1, "not_available": 0, "exception_lines": 1,
            "exception_amount": 7}  # fmt: skip
    line = {"sample_id": 1, "line_no": 2, "party": "CUST-0001", "invoice_no": "INV-9",
            "invoice_date": "2025-03-01", "amount_inr": 7, "check_name": "contract_covers",
            "evidence": "rate differs", "evidence_file": "c.pdf", "evidence_page": 3}  # fmt: skip
    text = walkthroughs_table({"walkthroughs": [walk], "walkthrough_exceptions": [line]}, RUPEES)
    assert "Lines with an exception" in text
    assert "#1.2" in text
    assert "rate differs" in text

    tax = {"period": "FY25", "scope": "standalone", "pbt": 100, "current_tax": 20,
           "deferred_tax": 5, "total_tax": 25, "effective_tax_rate": Decimal("0.25"),
           "net_deferred_tax": 9,
           "deferred_tax_movement": 3, "mat_credit": 11}  # fmt: skip
    text = tax_table({"tax": {"tax_charge": [tax]}, "scope": "standalone"}, RUPEES)
    assert "MAT credit" in text
    assert "Movement in the year" in text

    ret = {"period": "FY25", "return_type": "gstr3b", "months": 12, "taxable_value": 1,
           "output_tax": 2, "itc": 3, "rcm_liability": 4, "paid_cash": 5, "paid_credit": 6,
           "file_name": "g.xlsx"}  # fmt: skip
    assert "Input tax credit" in gst_returns_table({"tax": {"returns": [ret]}}, RUPEES)

    found = {"schedules": {"related_party": []}, "related_kinds": ["related_party"],
             "transactions": [],
             "pricing": [{"party": "CUST-0001", "kind": "sales", "period": "FY25",
                          "product": "<b>Widget</b>", "party_rate": 10.5, "others_rate": 12.25,
                          "difference_pct": -16.67}],
             "loans": [{"party": "CUST-0001", "ledger": "Director Loan", "period": "FY25",
                        "opening": 1, "closing": 2, "interest": 1, "implied_rate_pct": 9.0,
                        "average_basis": "opening and closing"}]}  # fmt: skip
    text = related_table({"disclosures": found}, RUPEES)
    assert "Pricing against other" in text
    assert "-16.67%" in text
    assert "Implied rate" in text
    assert "₹10.50" in text
    assert "\\<b\\>Widget\\</b\\>" in text
    assert "<b>" not in text


def test_the_judging_error_names_the_phrase_that_matched(root: Path) -> None:
    with pytest.raises(NarrativeJudges, match=r"matched: 'enterprise value'"):
        lint("## Findings\n\nThe enterprise value is lower.\n", "n")
    with pytest.raises(FddFindingInvalid, match=r"matched: 'buy'"):
        propose(root, observation="We would buy it.")


def finding_amount(
    tmp_path: Path, lines: list[tuple[bool, str | None, float, float | None]]
) -> object:
    path = tmp_path / "co.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO fdd_findings (engagement_id, area, title, observation, impact_type, "
            "severity, deal_consideration, evidence, recon_id, status, created_run_id, created_at, "
            "status_run_id, status_at) VALUES (1, 'revenue', 't', 'o', 'revenue', 'high', 'price', "
            "'e', 7, 'draft', 'r', now(), 'r', now())"
        )
        for no, (needs_query, currency, difference, amount_inr) in enumerate(lines, start=1):
            con.execute(
                "INSERT INTO recon_items (recon_id, item_no, kind, needs_query, currency, "
                "difference, amount_inr) VALUES (7, ?, 'difference', ?, ?, ?, ?)",
                [no, needs_query, currency, difference, amount_inr],
            )
    with connect(path) as con:
        return con.execute("SELECT amount FROM fdd_finding_rows").fetchone()[0]


def test_the_amount_is_the_sum_of_the_lines_that_need_a_query(tmp_path: Path) -> None:
    lines = [(True, None, -150000.0, None), (True, "INR", 50000.0, None), (False, None, 9.0, None)]

    assert finding_amount(tmp_path, lines) == 200000


def test_no_line_needing_a_query_is_no_amount_not_zero(tmp_path: Path) -> None:
    assert finding_amount(tmp_path, [(False, None, -7200000.0, None)]) is None


def test_a_foreign_line_with_no_rupee_amount_leaves_the_amount_unknown(tmp_path: Path) -> None:
    lines = [(True, None, -150000.0, None), (True, "USD", -1000.0, None)]

    assert finding_amount(tmp_path, lines) is None


def test_the_facts_say_each_note_of_the_metrics_once() -> None:
    note = (
        "annualised: the year is 9 months; not like for like: FY24 is restated (revenue ₹1 to ₹2, "
        "finding 1), FY23 is as first filed"
    )
    notes = {"revenue_growth": {"FY24": note}, "ebitda_growth": {"FY24": note, "FY21": "x"}}

    assert facts._notes(notes, ["revenue_growth", "ebitda_growth"], ["FY24"]) == [
        "  revenue_growth, ebitda_growth FY24: annualised: the year is 9 months",
        "  revenue_growth, ebitda_growth FY24: not like for like: FY24 is restated, FY23 is as "
        "first filed",
    ]


def test_stock_age_and_borrowing_name_the_periods_not_known() -> None:
    stock = {"period": "FY25", "items": 3, "closing_value": 900, "over_1_year": 100,
             "over_2_years": None, "from_before": None, "not_aged": 1,
             "above_value": 0}  # fmt: skip
    data = {"stub": None, "periods_shown": ["FY24", "FY25"], "stock_age": [stock],
            "borrowings": []}  # fmt: skip

    shown = fdd_tables.stock_age_table(data, RUPEES)
    assert "| 900.00 INR | 100.00 INR | not known | 1 of 3 items have no age |" in shown
    assert "Not known for FY24: no stock summary is loaded." in shown
    assert fdd_tables.borrowings_table(data, RUPEES).startswith("Not known: no loaded bank")

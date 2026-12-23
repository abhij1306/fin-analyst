"""The engagement's part of the report (fin.report.document) on the synthetic engagement of
tests/qoe_fixtures.py: references filled from the database, every figure traced to rows, the stub
and the narrative rules."""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fin.audit.errors import FigureReferenceUnknown, NarrativeHasTypedNumbers
from fin.config import Display
from fin.reconcile.recast_run import run_recast
from fin.report.dd_tables import adjustments_table
from fin.report.document import ALL_FIGURES, build
from fin.report.lint import lint
from fin.report.make import collect, make
from tests.helpers import run
from tests.qoe_fixtures import build_root

NARRATIVE = """
## Basis and scope

The stub is unaudited management accounts.

## Adjusted EBITDA

- Reported {{figure:reported_ebitda:FY25}}, adjusted {{figure:adjusted_ebitda:FY25}} in FY25.
- Proposed, not applied: {{figure:proposed_adjustments:FY25}}.

## Revenue, contracts and visibility

Project revenue was {{figure:passthrough_revenue:FY25}}; core {{figure:core_revenue:FY25}}.

## Working capital

Net working capital {{figure:net_working_capital:FY25}};
stub {{figure:net_working_capital:FY26-YTD-SEP}}.
"""

RUPEES = Display("rupees", 2, "minus", "INR")


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_root(tmp_path_factory.mktemp("qoe-report"))


def built(root: Path, narrative: str = NARRATIVE) -> str:
    lint(narrative, "n")
    return build("acme", "standalone", RUPEES, narrative, collect(root, "acme", "standalone"))[0]


def test_the_report_is_filled_from_the_database_with_every_section(root: Path) -> None:
    text = built(root)
    assert (
        "Reported 1,500,000.00 INR (management), adjusted 1,600,000.00 INR (management) in FY25."
        in text
    )
    assert "Proposed, not applied: 40,000.00 INR." in text
    assert (
        "Project revenue was 860,000.00 INR (management); core 250,000.00 INR (management)." in text
    )
    nwc_note = "without inventories, other current assets, other current liabilities: no ledger"
    assert (
        f"Net working capital 564,000.00 INR ({nwc_note});\nstub 650,000.00 INR ({nwc_note})."
        in text
    )
    assert "{{" not in text
    assert "FY26-YTD-SEP (unaudited management accounts)" in text
    assert "G1 Ingestion | open" in text
    assert "Pass-through (project revenue)" in text
    assert "## Analyses" in text
    assert "Basis: " in text
    assert "One-off legal fees" in text
    assert "proposed (not applied)" in text
    assert "registers.xlsx" in text
    assert "Trial Balance!" in text


def test_every_figure_a_narrative_may_use_has_a_value_or_is_n_a(root: Path) -> None:
    data = collect(root, "acme", "standalone")["engagement"]
    assert set(data["figures"]) == set(ALL_FIGURES)
    assert data["figures"]["adjusted_ebitda"]["FY25"] > data["figures"]["reported_ebitda"]["FY25"]
    assert data["figures"]["core_revenue"]["FY26-YTD-SEP"] is None


def test_a_typed_number_is_e602_and_a_bad_reference_is_e874(root: Path) -> None:
    with pytest.raises(NarrativeHasTypedNumbers):
        lint("## Summary\n\nEBITDA grew 12%.\n", "n")
    with pytest.raises(FigureReferenceUnknown, match="no figure made_up"):
        built(root, "## Summary\n\n{{figure:made_up:FY25}}\n")
    with pytest.raises(FigureReferenceUnknown, match="FY30 is not in the engagement"):
        built(root, "## Summary\n\n{{figure:adjusted_ebitda:FY30}}\n")


def test_the_first_run_writes_a_stub_that_names_the_sections(root: Path) -> None:
    result = make(run(root), "acme")
    assert result["status"] == "stub_written"
    text = Path(result["narrative_path"]).read_text(encoding="utf-8")
    assert "{{figure:adjusted_ebitda:FY25}}" in text
    assert "## Working capital" in text


def test_the_recast_is_in_the_report_once_it_has_run(root: Path, tmp_path: Path) -> None:
    assert "Recast by period" not in built(root)
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    run_recast(run(copy), "acme", "FY25")
    text = built(copy)
    assert "### Recast by period" in text
    assert "Service-period recast vs booked revenue" in text
    data = collect(copy, "acme", "standalone")["engagement"]
    assert data["figures"]["recast_revenue_effect"]["FY25"] is not None


def test_the_adjustments_table_shows_the_evidence_status() -> None:
    """DI-4: an accepted adjustment whose query was withdrawn says so; a proposed one is blank."""
    base = {"period": "FY25", "category": "normalisation", "view": "both",
            "revenue_effect": Decimal(0), "cost_effect": Decimal(-10), "amount": Decimal(10),
            "description": "one-off", "query_id": 3, "finding_id": None,
            "source_ref": None}  # fmt: skip
    data = {
        "adjustments": [
            base | {"adj_id": 1, "status": "accepted", "evidence_status": "withdrawn"},
            base | {"adj_id": 2, "status": "accepted", "evidence_status": "live"},
            base | {"adj_id": 3, "status": "proposed", "evidence_status": None},
        ]
    }

    text = adjustments_table(data, RUPEES)

    assert "Evidence status" in text
    assert "withdrawn" in text
    assert "live" in text

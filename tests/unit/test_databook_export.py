"""SPEC-22 item 13: `fin databook <co>` writes a new databook per run, values only, with a Checks
sheet whose rows must read 0 and are marked when not. Figures from tests/diligence_fixtures.py,
plus an audited FY25 sales register of 80,00,000 against audited revenue of 90,00,000, so the
register check reads 10,00,000, not 0."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from fin.actor import USER
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.diligence import adjustments
from fin.diligence.analysis_tables import BY_NAME
from fin.paths import company_db_path
from fin.services import diligence as services
from fin.services import reports
from tests.diligence_fixtures import build_root

REGISTER = (
    "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
    "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES (1, 1, "
    "'registers', 'reg.xlsx', 's', 'x', 'FY25', DATE '2024-04-01', DATE '2025-03-31', 'audited', "
    "'p', 'loaded', 'r0', now())",
    'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, invoice_date, '
    "amount_inr, period, run_id) VALUES (1, 'Sales', 2, 'sales', 'C1', 'INV-1', DATE '2024-06-01', "
    "8000000, 'FY25', 'r0')",
    "UPDATE documents SET basis = 'audited'",
    "UPDATE adjustments SET status = 'accepted'",
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = build_root(tmp_path)
    opened = services.open_engagement(root, "acme", services.Terms(["FY25"]), via="cli", actor=USER)
    assert opened.ok, opened.lines
    adjustments.propose(
        Run("adjust propose", {}, root), "acme", period="FY25", scope="standalone",
        category="normalisation", view="investor", description="=1+1 legal fees",
        amount=Decimal(100000), evidence=adjustments.Evidence(source_ref="Notes p. 3"),
    )  # fmt: skip
    with connect(company_db_path(root, "acme"), write=True) as con:
        for sql in REGISTER:
            con.execute(sql)
    return root


def build(root: Path) -> dict[str, object]:
    result = reports.build_databook(root, "acme", via="cli", actor=USER)
    assert result.ok, result.lines
    folder = root / "exports" / "acme" / "databook" / result.run_id
    return json.loads((folder / "manifest.json").read_text(encoding="utf-8"))


def test_two_runs_keep_two_databooks_with_the_same_data_hash(root: Path) -> None:
    first, second = build(root), build(root)

    assert first["run_id"] != second["run_id"]
    assert first["data_hash"] == second["data_hash"]
    books = sorted((root / "exports" / "acme" / "databook").glob("*/databook.xlsx"))
    assert [b.parent.name for b in books] == sorted([first["run_id"], second["run_id"]])


def test_a_check_not_0_is_marked_and_counted(root: Path) -> None:
    manifest = build(root)

    book = load_workbook(root / str(manifest["databook"]))
    rows = list(book["Checks"].iter_rows(min_row=3))
    statuses = [r[8].value for r in rows]
    assert manifest["checks_not_zero"] == statuses.count("not 0") == 1
    assert len(manifest["checks_not_zero_rows"]) == 1
    assert manifest["checks_not_computed"] == statuses.count("not computed")
    status = {(r[0].value, r[3].value): r for r in rows}
    register = status[("sales register total less audited revenue", "audited")]
    assert [c.value for c in register[4:9]] == [8, 9, -1, pytest.approx(-0.111111), "not 0"]
    assert register[0].fill.start_color.rgb.endswith("F4CCCC")
    assert register[0].font.bold
    for view in ("investor", "seller"):
        bridge = status[(f"bridge end less adjusted EBITDA, {view} view", view)]
        assert bridge[8].value == "0"
        assert not bridge[0].font.bold
    summary = {r[0]: r[1] for r in book["Summary"].iter_rows(values_only=True)}
    assert (summary["Checks not 0"], summary["Data hash"]) == (1, manifest["data_hash"])
    ebitda = list(book["Summary"].iter_rows(values_only=True))[-1]
    assert ebitda[:2] == ("standalone", "FY25")
    assert ebitda[2:6] == pytest.approx((1.5, 1.5, 1.6, 1.5))


def test_no_cell_holds_a_formula(root: Path) -> None:
    manifest = build(root)

    book = load_workbook(root / str(manifest["databook"]))
    cells = [c for sheet in book.worksheets for row in sheet.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    assert "=1+1 legal fees" in [c.value for c in cells]


def test_every_figure_sheet_has_an_evidence_class(root: Path) -> None:
    manifest = build(root)

    book = load_workbook(root / str(manifest["databook"]))
    figures = [s for s in book.worksheets if s.title not in ("Summary", "Checks")]
    assert [s.title for s in figures if "class" not in [c.value for c in s[2]]] == []
    assert "evidence_class" in [c.value for c in book["Revenue by class"][2]]
    assert "slice" in [c.value for c in book["Retention"][2]]
    ebitda = {c.value: i for i, c in enumerate(book["Adjusted EBITDA"][2])}
    assert book["Adjusted EBITDA"][3][ebitda["class"]].value in ("confirmed", "management")


def test_no_engagement_is_e873(tmp_path: Path) -> None:
    root = build_root(tmp_path)

    result = reports.build_databook(root, "acme", via="cli", actor=USER)

    assert (result.ok, result.code) == (False, "E873")
    assert not (root / "exports").exists()


def test_every_databook_sheet_name_fits_excel() -> None:
    assert [t.title for t in BY_NAME.values() if len(t.title) > 31] == []

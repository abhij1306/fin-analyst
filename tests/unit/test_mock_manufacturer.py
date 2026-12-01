"""The SPEC-23 row 7 files of the mock set (mock/extra/manufacturer/) load as mock/EXPECTED.md says:
the stock summary against inventories, the plant reading behind its measures, the pack's starter
proposals, and no lender metrics for interest income under revenue."""

import json
import shutil
from pathlib import Path

import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.audit.logger import Run
from fin.cli import app
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from mock.generator import manufacturer_extra as mx

pytestmark = pytest.mark.timeout(240)
runner = CliRunner()
EXTRA = Path(__file__).resolve().parents[2] / "mock" / "extra"
CO = mx.CODE


def fin(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return " ".join(result.output.split())


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("template") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, CO), "company")
    with connect(company_db_path(root, CO), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path(shutil.copytree(template, tmp_path / "data"))
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def rows(root: Path, sql: str) -> list[tuple]:
    with connect(company_db_path(root, CO)) as con:
        return con.execute(sql).fetchall()


def test_the_stock_summary_is_checked_against_inventories(root: Path) -> None:
    fin("ingest", CO, str(EXTRA / mx.STATEMENTS_FILE))
    shown = fin("ingest", CO, str(EXTRA / mx.STOCK_FILE), "--kind", "stock")
    assert "4 new stock groups waiting for a class" in shown
    assert rows(root, "SELECT count(*) FROM stock_lines") == [(len(mx.STOCK),)]
    found = rows(root, "SELECT stock_closing, inventories, difference FROM stock_vs_inventories")
    difference = mx.stock_closing() - mx.inventories()
    assert found == [(mx.stock_closing(), mx.inventories(), difference)]
    assert rows(root, "SELECT count(*) FROM findings WHERE finding = 'stock_differs'") == [(1,)]
    assert rows(root, "SELECT count(*) FROM metrics WHERE category = 'lender'") == [(0,)]
    refused = fin("review", "confirm", CO, "1", "--stock", "--class", "revenue", code=2)
    assert "E885" in refused


def audit(root: Path, sql: str) -> list[tuple]:
    with connect(audit_db_path(root)) as con:
        return con.execute(sql).fetchall()


def test_stock_groups_are_proposed_then_decided_only_by_the_user(
    root: Path, tmp_path: Path
) -> None:
    fin("ingest", CO, str(EXTRA / mx.STATEMENTS_FILE))
    fin("ingest", CO, str(EXTRA / mx.STOCK_FILE), "--kind", "stock")
    groups = [g for (g,) in rows(root, "SELECT stock_group FROM stock_groups ORDER BY 1")]
    classes = ["finished_goods", "raw_materials", "stores_and_spares", "work_in_progress"]
    proposals = [
        {"stock_group": g, "class": c, "confidence": 0.4 if n == 0 else 0.9, "reason": "as named"}
        for n, (g, c) in enumerate(zip(groups, classes, strict=True))
    ]
    path = tmp_path / "stock.json"
    for bad, said in (
        ([proposals[0], proposals[0]], "is proposed twice"),
        ([proposals[0] | {"class": "revenue"}], "the class must be an account under inventories"),
        ([proposals[0] | {"stock_group": "Nope"}], "'Nope' is not a group of a loaded stock"),
        ([proposals[0] | {"reason": " "}], "'reason' must say why, as text"),
    ):
        path.write_text(json.dumps(bad), encoding="utf-8")
        assert said in fin("map", "stock", CO, str(path), code=2)
    assert rows(root, "SELECT DISTINCT status FROM stock_groups") == [("pending",)]

    path.write_text(json.dumps(proposals), encoding="utf-8")
    fin("map", "stock", CO, str(path))
    ids = dict(rows(root, "SELECT stock_group, stock_group_id FROM stock_groups"))
    first, second, third = (str(ids[g]) for g in groups[:3])
    fin("review", "confirm", CO, first, "--stock")
    fin("review", "confirm", CO, second, "--stock", "--class", "other_inventories")
    fin("review", "reject", CO, third, "--stock")
    path.write_text(json.dumps([proposals[0] | {"class": "loose_tools"}]), encoding="utf-8")
    refused = fin("map", "stock", CO, str(path), code=2)

    assert f"{groups[0]!r} is confirmed as finished_goods; only the user changes it" in refused
    assert rows(root, "SELECT stock_group, status, account FROM stock_groups ORDER BY 1") == [
        (groups[0], "confirmed", "finished_goods"),
        (groups[1], "confirmed", "other_inventories"),
        (groups[2], "rejected", None),
        (groups[3], "proposed", "work_in_progress"),
    ]
    decided = audit(
        root,
        "SELECT raw_label, account, decision, section FROM mapping_decisions "
        "WHERE scope = 'stock' AND decision <> 'proposed' ORDER BY recorded_at",
    )
    assert decided == [
        (groups[0], "finished_goods", "confirmed", "stock group"),
        (groups[1], "other_inventories", "edited", "stock group"),
        (groups[2], "stores_and_spares", "rejected", "stock group"),
    ]
    assert audit(root, "SELECT count(*) FROM events WHERE error_code = 'E302'") == [(1,)]


def test_a_stock_summary_with_no_item_row_loads_nothing(root: Path, tmp_path: Path) -> None:
    (sheet,) = mx.stock_summary()
    book = Workbook()
    ws = book.active
    for row in sheet.rows[:4] + sheet.rows[-1:]:
        ws.append(row)
    path = tmp_path / "empty_stock.xlsx"
    book.save(path)
    assert "E883" in fin("ingest", CO, str(path), "--kind", "stock", code=2)
    assert rows(root, "SELECT count(*) FROM stock_lines") == [(0,)]


def test_a_blank_closing_value_is_not_compared(root: Path, tmp_path: Path) -> None:
    fin("ingest", CO, str(EXTRA / mx.STATEMENTS_FILE))
    (sheet,) = mx.stock_summary()
    book = Workbook()
    ws = book.active
    for n, row in enumerate(sheet.rows):
        ws.append([*row[:-1], None] if n == 4 else row)
    path = tmp_path / "blank_stock.xlsx"
    book.save(path)
    shown = fin("ingest", CO, str(path), "--kind", "stock")
    assert "1 items have a blank closing value: the stock total for FY25 is not compared" in shown
    assert rows(root, "SELECT blank_values, difference FROM stock_vs_inventories") == [(1, None)]
    assert rows(root, "SELECT count(*) FROM findings WHERE finding = 'stock_differs'") == [(0,)]


def test_an_item_whose_quantities_do_not_tie_is_a_finding(root: Path, tmp_path: Path) -> None:
    (sheet,) = mx.stock_summary()
    book = Workbook()
    ws = book.active
    for n, row in enumerate(sheet.rows):
        ws.append([*row[:10], row[10] + 1, *row[11:]] if n == 4 else
                  [*row[:6], None, *row[7:]] if n == 5 else row)  # fmt: skip
    path = tmp_path / "untied_stock.xlsx"
    book.save(path)
    shown = fin("ingest", CO, str(path), "--kind", "stock")
    assert "finding: 1 items whose closing quantity is not opening + inwards - outwards" in shown
    assert "1 items have a blank quantity: their movement is not tied" in shown
    found = rows(
        root, "SELECT label, difference FROM findings WHERE finding = 'stock_movement_differs'"
    )
    assert found == [(f"{mx.STOCK[0][0]} ({mx.STOCK[0][3]})", 1)]
    assert rows(root, "SELECT count(*) FROM stock_lines") == [(len(mx.STOCK),)]


def test_the_plant_reading_loads_once_its_measures_are_confirmed(root: Path) -> None:
    reading, report = str(EXTRA / mx.READING_FILE), str(EXTRA / mx.PLANT_FILE)
    assert "E726" in fin("figures", "load", CO, reading, "--from", report, code=2)
    shown = fin("pack", "propose", CO, "manufacturing")
    assert "measure production: proposed" in shown
    assert "metric capacity_utilisation: skipped" in shown
    assert "check stock_summary_ties_to_inventories: proposed" in shown
    fin("measure", "confirm", "production")
    fin("measure", "confirm", "installed_capacity")
    assert "8 operating figures loaded" in fin("figures", "load", CO, reading, "--from", report)
    again = fin("pack", "propose", CO, "manufacturing")
    assert "metric capacity_utilisation: proposed" in again
    assert "measure production: skipped" in again
    total = rows(
        root,
        "SELECT sum(value) FROM operating_figures_current "
        "WHERE measure = 'production' AND period = 'FY25'",
    )
    assert total == [(10_200,)]

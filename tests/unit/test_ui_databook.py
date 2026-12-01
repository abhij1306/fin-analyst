"""One display setting changes the unit in the CLI, the statements screen, the Excel export and the
report alike."""

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from typer.testing import CliRunner

from fin.cli import app
from fin.config import DEFAULT_CONFIG_TOML, load_config
from fin.report.data import collect
from fin.report.render import build
from fin.ui.server import create_app
from fin.workbook import export_workbook
from tests.statements_fixtures import make_statements_root
from tests.unit.test_databook import LAKHS


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_statements_root(tmp_path_factory.mktemp("databook"))


def test_one_setting_changes_the_unit_in_all_four_outputs(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Total assets FY25 is 16,40,000 rupees: 16.40 in lakhs to two decimals, everywhere."""
    (root / "config.toml").write_text(LAKHS, encoding="utf-8")
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    try:
        shown = CliRunner().invoke(app, ["statements", "acme", "--layout", "databook"])
        assert shown.exit_code == 0, shown.output
        assert "acme balance sheet, standalone (INR lakh)" in shown.output
        [line] = [t for t in shown.output.splitlines() if "Total assets" in t]
        assert line.split()[-2:] == ["12.00", "16.40"]

        client = TestClient(create_app(root, "t", 8765), base_url="http://127.0.0.1:8765")
        client.get("/?token=t")
        page = client.get("/partials/statements?company=acme&statement=balance_sheet").text
        row = page.split("Total assets", 1)[1].split("</tr>", 1)[0]
        assert re.findall(r'hx-target="#source"[^>]*>([^<]+)</a>', row) == ["12.00", "16.40"]

        sheet = load_workbook(export_workbook(root, "acme"))["Balance sheet standalone"]
        assert sheet["A1"].value == "acme: Balance sheet, standalone (INR lakh)"
        [cells] = [r for r in sheet.iter_rows(min_row=3) if r[0].value == "Total assets"]
        assert [c.value for c in cells[1:]] == [12, 16.4]
        assert cells[2].number_format == '#,##0.00;(#,##0.00);"–"'

        display = load_config(root).display_for("acme")
        qmd = build("acme", "standalone", display, "", collect(root, "acme", "standalone")).qmd
        assert "| Total assets | 12.00 INR lakh | 16.40 INR lakh |" in qmd
    finally:
        (root / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")

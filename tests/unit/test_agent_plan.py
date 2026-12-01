"""`fin plan` (SPEC-23 row 2): tb_vs_statements applies once its inputs are loaded, ran after it
runs, and is stale after a new load changes what it compares; `fin plan --json` prints one
object."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import recon
from fin.paths import audit_db_path, company_db_path
from fin.services.plan import plan
from tests.tally_fixtures import write_trial_balance
from tests.unit.recon_fixtures import load, make_template, map_all, run

runner = CliRunner()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def tb_state(root: Path) -> dict[str, Any]:
    [row] = [
        r
        for r in plan(run(root), "acme")["reconciliations"]
        if r["name"] == recon.NAME and r["period"] == "FY25"
    ]
    return row


def test_plan_names_a_run_that_a_later_load_made_stale(root: Path, tmp_path: Path) -> None:
    assert tb_state(root)["state"] == "cannot run"
    assert tb_state(root)["needs"] == "a loaded trial balance"

    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    assert tb_state(root)["state"] == "applies"

    recon.tb_vs_statements(run(root), "acme", "FY25")
    ran = tb_state(root)
    assert ran["state"] == "ran"
    assert ran["run_id"]

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE source_files SET status = 'superseded' WHERE kind = 'trial_balance'")
    load(root, write_trial_balance(tmp_path / "tb2.xlsx", plant=True), "trial_balance")

    stale = tb_state(root)
    assert stale["state"] == "stale"
    assert stale["run_id"] == ran["run_id"]


def test_plan_json_is_one_object_and_text_names_each_state(root: Path) -> None:
    result = runner.invoke(app, ["plan", "acme", "--json"], env={"FIN_DATA_DIR": str(root)})

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["company"] == "acme"
    assert {r["state"] for r in data["reconciliations"]} <= {
        "applies",
        "cannot run",
        "ran",
        "stale",
    }
    assert data["rules"]

    text = runner.invoke(app, ["plan", "acme"], env={"FIN_DATA_DIR": str(root)})
    assert text.exit_code == 0, text.output
    assert "tb_vs_statements FY25: cannot run: needs a loaded trial balance" in text.stdout

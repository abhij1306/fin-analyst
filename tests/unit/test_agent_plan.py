"""The one state command (SPEC-23 row 2, MEMORY-10): tb_vs_statements applies once its inputs are
loaded, ran after it runs, and is stale after a new load changes what it compares; `fin status`
shows that plan beside the status, works without an engagement, and lists every stored item that
applies to the company with its status."""

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path
from fin.reconcile import run_new
from fin.reconcile import tb_vs_statements as tb
from fin.services.plan import NOT_LOADED, plan
from fin.services.state import format_state
from tests.helpers import run
from tests.tally_fixtures import write_trial_balance
from tests.unit.recon_fixtures import load, make_template, map_all

runner = CliRunner()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    return root


def tb_state(root: Path) -> dict[str, Any]:
    [row] = [
        r
        for r in plan(run(root), "acme")["reconciliations"]
        if r["name"] == tb.NAME and r["period"] == "FY25"
    ]
    return row


def test_plan_names_a_run_that_a_later_load_made_stale(root: Path, tmp_path: Path) -> None:
    assert tb_state(root)["state"] == "cannot run"
    assert tb_state(root)["needs"] == NOT_LOADED

    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    assert tb_state(root)["state"] == "applies"

    run_new(run(root), "acme", tb.NAME, "FY25")
    ran = tb_state(root)
    assert ran["state"] == "ran"
    assert ran["run_id"]

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE source_files SET status = 'superseded' WHERE kind = 'trial_balance'")
    load(root, write_trial_balance(tmp_path / "tb2.xlsx", plant=True), "trial_balance")

    stale = tb_state(root)
    assert stale["state"] == "stale"
    assert stale["run_id"] == ran["run_id"]


def status_of(root: Path) -> Any:
    args = ["status", "acme", "--full", "--json"]
    result = runner.invoke(app, args, env={"FIN_DATA_DIR": str(root)})
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_status_shows_the_plan_of_the_open_engagement(root: Path) -> None:
    [data] = status_of(root)

    assert data["company"] == "acme"
    states = {r["state"] for r in data["plan"]["reconciliations"]}
    assert states <= {"applies", "cannot run", "ran", "stale"}
    assert set(data["plan"]) == {
        "company", "engagement_id", "periods", "not_available", "reconciliations", "forensic"
    }  # fmt: skip
    assert data["memory"]["rules"]
    text = format_state([data])
    assert f"  tb_vs_statements FY25: cannot run: needs {NOT_LOADED}" in text
    assert "rules: " in text
    env = {"FIN_DATA_DIR": str(root)}
    brief = runner.invoke(app, ["status", "acme"], env=env).stdout
    assert len(brief) < len(text)
    assert "    cannot run for one or more periods: " in brief
    assert "tb_vs_statements" in brief
    assert "at fin's default (`fin status --full` lists them)" in brief


def test_status_answers_without_an_engagement_and_lists_what_is_stored(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE engagement SET status = 'closed'")
    measure = ["measure", "propose", "production", "--unit", "MT", "--label", "Production"]
    measure += ["--description", "Tonnes produced in the period"]
    proposed = runner.invoke(app, measure, env={"FIN_DATA_DIR": str(root)})
    assert proposed.exit_code == 0, proposed.output
    (root / "templates").mkdir(exist_ok=True)
    (root / "templates" / "data_pack.toml").write_text("", encoding="utf-8")

    [data] = status_of(root)

    assert data["plan"] is None
    memory = data["memory"]
    assert [(m["measure"], m["status"]) for m in memory["measures"]] == [("production", "proposed")]
    kept = [(t["template"], t["state"]) for t in memory["templates"]]
    assert kept == [("data_pack", "unconfirmed")]
    assert set(memory) == {
        "playbook", "rules", "metrics", "checks", "measures", "profiles", "templates"
    }  # fmt: skip
    text = format_state([data])
    assert "    measures (every company): production proposed" in text
    assert "templates in the data folder (every company): data_pack unconfirmed" in text
    assert "1 measures to confirm or reject (shared by every company)" in text


def test_an_unreadable_playbook_is_named_in_the_memory_not_a_failure(root: Path) -> None:
    (root / "playbook.toml").write_text("[[entries]\n", encoding="utf-8")

    [data] = status_of(root)

    assert data["playbook_problem"].startswith("E712")
    assert data["diligence"] is not None
    assert data["plan"] is None
    assert data["memory"]["playbook"]["problem"].startswith("E712")
    assert data["memory"]["rules"] == []

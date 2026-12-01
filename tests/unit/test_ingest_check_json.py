"""`fin ingest --check` writes nothing, `fin ingest --json` prints one object with an entry per
file, and `fin metric confirm` prints only JSON (SPEC-23 row 2)."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.config import DEFAULT_CONFIG_TOML
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path
from tests.unit.question_fixtures import copy_root, make_template

runner = CliRunner()
NAME = "Kestrel_Forgings_Financials_FY23-FY25.xlsx"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inbox_file(data_root: Path, samples: Path) -> Path:
    inbox = data_root / "inbox" / "kestrel"
    inbox.mkdir(parents=True)
    return Path(shutil.copy(samples / "clean" / "kestrel" / NAME, inbox / NAME))


def test_check_reads_the_file_and_writes_no_database(data_root: Path, samples: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    path = inbox_file(data_root, samples)

    first = runner.invoke(app, ["ingest", "kestrel", str(path), "--check", "--json"])

    assert first.exit_code == 0, first.output
    data = json.loads(first.stdout)
    assert set(data) == {"files", "refreshed", "run_id"}
    assert data["refreshed"] is None
    [entry] = data["files"]
    assert (entry["company"], entry["file"], entry["outcome"]) == ("kestrel", NAME, "checked")
    assert entry["kind"] == "statements"
    assert entry["loaded_as"] is None
    assert entry["facts"] > 0
    assert entry["next"].startswith("uv run fin ingest kestrel ")
    assert not company_db_path(data_root, "kestrel").exists()
    assert path.is_file()

    ensure_database(company_db_path(data_root, "kestrel"), "company")
    before = digest(company_db_path(data_root, "kestrel"))

    again = runner.invoke(app, ["ingest", "kestrel", str(path), "--check"])

    assert again.exit_code == 0, again.output
    assert "nothing loaded (--check)" in again.stdout
    assert digest(company_db_path(data_root, "kestrel")) == before


def test_check_takes_one_file_and_not_force(data_root: Path, samples: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    path = inbox_file(data_root, samples)

    result = runner.invoke(app, ["ingest", "kestrel", str(path), "--check", "--force"])

    assert result.exit_code == 2
    assert "--check needs PATH to be one file" in result.output


def test_ingest_json_is_one_object_with_an_entry_per_file(data_root: Path, samples: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    inbox_file(data_root, samples)

    result = runner.invoke(app, ["ingest", "kestrel", "--json"])

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert set(data) == {"files", "refreshed", "run_id"}
    [entry] = data["files"]
    assert entry["file"] == NAME
    assert entry["outcome"] == "loaded"
    assert entry["doc_id"] == 1
    assert entry["periods"]
    assert entry["code"] is None
    assert data["run_id"]
    assert data["refreshed"]


@pytest.fixture
def metric_root(data_root: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    copied = copy_root(make_template(tmp_path_factory), data_root)
    (copied / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    ensure_database(audit_db_path(copied), "audit")
    (copied / "logs").mkdir(exist_ok=True)
    return copied


def test_metric_confirm_prints_only_json(metric_root: Path) -> None:
    proposed = runner.invoke(
        app,
        [
            *("metric", "propose", "cash_conv", "cfo / revenue", "--unit", "ratio"),
            *("--label", "Cash conversion", "--category", "cash_flow"),
            *("--definition", "Cash per revenue.", "--company", "acme"),
        ],
    )
    assert proposed.exit_code == 0, proposed.output
    assert json.loads(proposed.stdout)["status"] == "proposed"
    added = runner.invoke(app, ["metric", "confirm", "cash_conv", "--company", "acme"])

    assert added.exit_code == 0, added.output
    data = json.loads(added.stdout)
    assert data["refreshed"]["companies"] == 1

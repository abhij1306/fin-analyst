"""A changed view reaches an existing data folder (SPEC-23 row 3): `fin update` runs
`fin views refresh`, which backs each company database up and re-creates its views and macros in
one transaction; the next command re-creates the views of a database made from other view
statements, with no manual step and no data rewritten; a table change is still E002; a refresh that
fails is E508 and changes nothing."""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import fin.update
from fin.audit.errors import DependencyVersionMismatch, ViewRefreshFailed
from fin.audit.logger import Run
from fin.cli import app
from fin.config import DEFAULT_CONFIG_TOML
from fin.db.conn import connect
from fin.db.schema import ensure_database, refresh_views, views_behind
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from fin.query.run import run_select
from fin.services.views import refresh
from tests.unit.question_fixtures import copy_root, make_template

pytestmark = pytest.mark.timeout(240)
runner = CliRunner()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_template(tmp_path_factory)


@pytest.fixture
def root(data_root: Path, template: Path) -> Path:
    copied = copy_root(template, data_root)
    (copied / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    ensure_database(audit_db_path(copied), "audit")
    (copied / "logs").mkdir(exist_ok=True)
    return copied


def emptied(root: Path) -> None:
    """current_facts as an older fin might have left it: the same columns, another definition,
    made from other view statements."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("CREATE OR REPLACE MACRO fin_views_sha256() AS 'an older fin'")
        [(sql,)] = con.execute(
            "SELECT sql FROM duckdb_views() WHERE view_name = 'current_facts_query'"
        ).fetchall()
        body = re.sub(r"^CREATE VIEW \w+ AS ", "", sql.strip().rstrip(";"), flags=re.I)
        con.execute(
            f"CREATE OR REPLACE VIEW current_facts_query AS SELECT * FROM ({body}) WHERE false"
        )


def facts_shown(root: Path) -> int:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute("SELECT count(*) FROM current_facts").fetchall()[0][0]


def test_update_refreshes_a_changed_view_and_backs_the_database_up(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    emptied(root)
    assert facts_shown(root) == 0
    steps: list[str] = []

    def fake_run(
        run: Any, step: str, command: list[str], cwd: Path, *, must_succeed: bool = True
    ) -> subprocess.CompletedProcess[str]:
        steps.append(step)
        if step == "fin views refresh":
            refresh(Run("views refresh", {}, root), None)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(fin.update, "_run", fake_run)

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert steps.index("fin views refresh") < steps.index("fin doctor")
    assert facts_shown(root) > 0
    assert list((root / "backups").glob("*/companies/acme.duckdb"))


def test_the_next_command_refreshes_older_views_and_keeps_the_data(root: Path) -> None:
    path = company_db_path(root, "acme")
    with connect(path) as con:
        before = con.execute("SELECT count(*), sum(value) FROM facts").fetchall()
    emptied(root)
    assert facts_shown(root) == 0

    result = runner.invoke(app, ["status", "acme"])

    assert result.exit_code == 0, result.output
    assert facts_shown(root) > 0
    with connect(path) as con:
        assert con.execute("SELECT count(*), sum(value) FROM facts").fetchall() == before
        assert not views_behind(con, "company")


def test_a_question_reads_the_current_views(root: Path) -> None:
    emptied(root)

    rows = run_select(root, "acme", "SELECT count(*) AS n FROM current_facts")

    assert rows[0]["n"] > 0


def test_a_table_change_is_still_e002(root: Path) -> None:
    path = company_db_path(root, "acme")
    with connect(path, write=True) as con:
        con.execute("DROP TABLE saved_metric_operands")

    with pytest.raises(DependencyVersionMismatch) as error:
        refresh_views(path)

    assert "move the data folder away" in str(error.value)


def test_a_failed_refresh_is_e508_and_changes_nothing(root: Path) -> None:
    emptied(root)
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO saved_metrics (metric, unit, periods, label, category, definition, "
            "formula, status, actor, on_request, added_at, run_id) VALUES ('gone', 'ratio', "
            "'all', 'Gone', 'cash_flow', 'G.', 'gone_account / revenue', 'confirmed', 'user', "
            "false, now(), 'r')"
        )

    with pytest.raises(ViewRefreshFailed) as error:
        refresh_views(company_db_path(root, "acme"))

    assert "E508" in str(error.value)
    assert facts_shown(root) == 0

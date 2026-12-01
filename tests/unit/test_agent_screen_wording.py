"""SPEC-23 row 2 on the screens: the next steps the CLI prints name commands, and a screen never
does (docs/ui.md). The Files screen's step for each failure code names no command and the code has
its row in errors.md; a failed file's job line leaves out the CLI's `next:` line, which the CLI
still prints; the Engagement screen's plan rows say what a check needs without the command."""

import re
import shutil
from pathlib import Path

import pytest
import typer

from fin.audit import codes
from fin.cli import app
from fin.db.schema import ensure_database
from fin.paths import audit_db_path
from fin.services.ingest import ingest_files
from fin.services.plan import CANNOT_RUN, plan
from fin.ui import diligence_screens
from fin.ui.diligence_screens import engagement_screen
from fin.wording import on_screen
from tests.unit.recon_fixtures import make_template, run

SUBCOMMANDS = sorted(typer.main.get_command(app).commands)  # type: ignore[attr-defined]
CLI_TEXT = re.compile(r"\x60|\bfin (?:" + "|".join(SUBCOMMANDS) + r")\b|(?<![\w-])--[a-z]")


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def test_no_screen_step_of_any_code_names_a_command() -> None:
    steps = {code: codes.screen_step(code, {"company": "acme"}) for code in codes.rows()}
    assert [code for code, step in steps.items() if CLI_TEXT.search(step or "")] == []
    assert [code for code, step in steps.items() if not step] == []


def test_a_failed_file_names_its_next_step_on_the_cli_and_not_on_a_screen(
    root: Path, tmp_path: Path
) -> None:
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")

    [line] = ingest_files(run(root), [("acme", [bad])], False)

    assert "failed (E10" in line
    assert "\n  next: " in line
    assert "next:" not in on_screen(line)
    assert on_screen(line).startswith("[1/1] acme/bad.xlsx: failed (E10")


def test_the_engagement_plan_says_what_a_check_needs_without_a_command(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = plan(run(root), "acme")
    need = "acme FY25: no loaded sales register (`fin ingest acme <file> --kind registers`)"
    data["reconciliations"][0] |= {"state": CANNOT_RUN, "needs": need}
    monkeypatch.setattr(diligence_screens, "plan", lambda *_: data)

    rows = engagement_screen(root, "acme")["plan"]["rows"]

    assert rows[0]["detail"] == "cannot run: needs acme FY25: no loaded sales register"
    assert [r["detail"] for r in rows if CLI_TEXT.search(r["detail"])] == []

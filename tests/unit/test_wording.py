"""Each message that names a CLI command has a screen wording beside it (src/fin/wording.py): the
CLI prints its own text unchanged and a screen shows the one that names its control. The next steps
the CLI prints name commands and a screen never does (docs/ui.md): the Files screen's step for each
failure code, a failed file's job line (without the CLI's `next:` line) and the Engagement screen's
plan rows."""

import re
from pathlib import Path

import pytest
import typer

from fin import wording
from fin.audit import codes
from fin.cli import app
from fin.db.schema import ensure_database
from fin.paths import audit_db_path
from fin.services.ingest import ingest_files
from fin.services.plan import CANNOT_RUN, plan
from fin.ui import diligence_screens
from fin.ui.diligence_screens import engagement_screen
from fin.wording import Worded, on_screen
from tests.helpers import run
from tests.unit.recon_fixtures import make_template

CASES = [
    (
        wording.no_open_engagement("acme", ["FY24", "FY25"]),
        "fin engagement open acme --periods FY24,FY25",
        "Engagement screen",
    ),
    (wording.engagement_closed("acme"), "fin engagement open acme", "Engagement screen"),
    (wording.no_approved_query("acme"), "fin query approve acme", "Queries screen"),
    (wording.no_proposed_sector("customer #1"), "--sector", "Use sector"),
    (
        wording.lines_not_in_a_query("2 lines", "acme"),
        "fin query raise acme --items",
        "Differences",
    ),
    (
        wording.run_again("not run", "fin reconcile acme rcm --period FY25"),
        "fin reconcile",
        "assistant",
    ),
    (
        wording.payroll_unit_question("acme", "p.xlsx"),
        "fin payroll confirm-unit acme p.xlsx",
        "Files",
    ),
    (wording.payroll_unit_line("waits", "acme", "p.xlsx"), "fin payroll confirm-unit", "Files"),
    (wording.credit_terms_changed("terms 45 days", "acme"), "fin reconcile acme", "Differences"),
]


@pytest.mark.parametrize(("message", "cli", "screen"), CASES)
def test_the_cli_keeps_its_command_and_the_screen_names_its_control(
    message: Worded, cli: str, screen: str
) -> None:
    assert cli in message
    assert screen in on_screen(message)
    assert "fin " not in on_screen(message).replace("fin reads", "")
    assert "--" not in on_screen(message)


def test_the_cli_text_is_what_it_was_before() -> None:
    assert wording.no_proposed_sector("customer #1") == (
        "customer #1 has no proposed sector; give one with --sector"
    )
    assert wording.run_again("x", "fin recast run acme") == "x (`fin recast run acme`)"


def test_a_plain_message_is_shown_as_it_is() -> None:
    assert on_screen("plain") == "plain"
    assert on_screen(None) == ""


SUBCOMMANDS = sorted(typer.main.get_command(app).commands)  # type: ignore[attr-defined]
CLI_TEXT = re.compile(r"\x60|\bfin (?:" + "|".join(SUBCOMMANDS) + r")\b|(?<![\w-])--[a-z]")


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    return root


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

    rows = engagement_screen(root, "acme", {"tab": "plan"})["plan"]["rows"]

    assert rows[0]["detail"] == "needs acme FY25: no loaded sales register"
    assert [r["detail"] for r in rows if CLI_TEXT.search(r["detail"])] == []

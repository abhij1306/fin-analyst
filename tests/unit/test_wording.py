"""Messages that name the command to run next (src/fin/wording.py): each names its command, and a
failed file's line ends with its next step."""

from pathlib import Path

import pytest

from fin import wording
from fin.db.schema import ensure_database
from fin.paths import audit_db_path
from fin.services.ingest import ingest_files
from tests.helpers import run
from tests.unit.recon_fixtures import make_template

CASES = [
    (
        wording.no_open_engagement("acme", ["FY24", "FY25"]),
        "fin engagement open acme --periods FY24,FY25",
    ),
    (wording.engagement_closed("acme"), "fin engagement open acme"),
    (wording.no_approved_query("acme"), "fin query approve acme"),
    (wording.no_proposed_sector("customer #1"), "--sector"),
    (wording.lines_not_in_a_query("2 lines", "acme"), "fin query raise acme --items"),
    (wording.run_again("not run", "fin reconcile acme rcm --period FY25"), "fin reconcile"),
    (wording.payroll_unit_question("acme", "p.xlsx"), "fin payroll confirm-unit acme p.xlsx"),
    (wording.payroll_unit_line("waits", "acme", "p.xlsx"), "fin payroll confirm-unit"),
    (wording.credit_terms_changed("terms 45 days", "acme"), "fin reconcile acme"),
]


@pytest.mark.parametrize(("message", "cli"), CASES)
def test_each_message_names_its_command(message: str, cli: str) -> None:
    assert cli in message


def test_the_cli_text_is_what_it_was_before() -> None:
    assert wording.no_proposed_sector("customer #1") == (
        "customer #1 has no proposed sector; give one with --sector"
    )
    assert wording.run_again("x", "fin recast run acme") == "x (`fin recast run acme`)"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    return root


def test_a_failed_file_names_its_next_step(root: Path, tmp_path: Path) -> None:
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")

    [line] = ingest_files(run(root), [("acme", [bad])], False)

    assert line.startswith("[1/1] acme/bad.xlsx: failed (E10")
    assert "\n  next: " in line

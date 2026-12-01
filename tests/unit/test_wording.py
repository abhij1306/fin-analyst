"""Each message that names a CLI command has a screen wording beside it (src/fin/wording.py): the
CLI prints its own text unchanged and a screen shows the one that names its control."""

import pytest

from fin import wording
from fin.wording import Worded, on_screen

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

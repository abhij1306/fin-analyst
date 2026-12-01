"""What the web UI chat lets Claude run (fin.ui.chat_args): Allow once is never offered for a fin
command with a shell expansion or a chain, fin reads and proposals run without asking and the rest
asks (Allow once on the chat: test_ui_chat_allow.py)."""

import json

import pytest

from fin.audit.errors import FinError
from fin.decisions import ASKS, DECISIONS, ON_THE_USERS_WORDS
from fin.ui import chat_args

EXPANDED = [
    "a=approve; uv run fin gate $a acme G2",
    "uv run fin gate `echo approve` acme G2",
    "uv run fin gate status acme && uv run fin gate approve acme G2",
    "uv run fin fdd finding $(printf final) acme 3",
    "uv run fin status acme & uv run fin gate approve acme G2",
    "uv run fin status acme\nuv run fin query approve acme 1",
    "(uv run fin adjust accept acme 1)",
    "uv run fin \"gate\" ap''prove acme G2",
    "uv run  fin   review\tconfirm acme 1",
]


@pytest.mark.parametrize("command", EXPANDED)
def test_a_fin_command_with_a_shell_expansion_is_never_allowed_once(command: str) -> None:
    assert chat_args.is_decision(command)
    assert chat_args.once_rule("Bash", {"command": command}) is None
    with pytest.raises(FinError):
        chat_args.checked_rule(f"Bash({command})")


@pytest.mark.parametrize(
    "command",
    [
        "uv run fin review list acme --json; uv run fin playbook show acme | tee out.txt",
        "uv run fin status acme & rm -rf reports",
        "uv run fin status acme\nrm -rf reports",
    ],
)
def test_a_chain_of_reads_is_not_a_decision_but_is_never_allowed_once(command: str) -> None:
    assert not chat_args.is_decision(command)
    assert chat_args.once_rule("Bash", {"command": command}) is None
    with pytest.raises(FinError):
        chat_args.checked_rule(f"Bash({command})")


def test_the_chat_runs_fin_reads_and_proposals_without_asking_and_asks_for_the_rest() -> None:
    """UI-12: every fin command but the asks is allowed; the decisions stay denied."""
    argv = chat_args.turn_argv(["claude"], "sid", started=False)
    rules = json.loads(argv[argv.index("--settings") + 1])["permissions"]
    assert set(rules) == {"allow", "ask"}
    for command in ("review list", "map", "playbook show", "gate status", "metric propose"):
        assert f"Bash(uv run fin {command} *)" in rules["allow"]
    asked = ("sql", "delete", "document delete", "figures delete", "engagement close")
    for command in (*asked, "playbook add", "fact correct", "document basis", "update", "ui"):
        assert f"Bash(uv run fin {command} *)" in rules["ask"]
    assert not {"Bash(fin fact *)", "Bash(fin ui *)", "Bash(fin update *)"} & set(rules["allow"])
    held = [*DECISIONS, *ASKS, *ON_THE_USERS_WORDS]
    for rule in rules["allow"]:
        assert rule.startswith(("Bash(fin ", "Bash(uv run fin ")), rule
        prefix = rule.removeprefix("Bash(").removesuffix("*)")
        for words in held:
            for way in ("fin", "uv run fin"):
                assert not f"{way} {' '.join(words)} ".startswith(prefix), (rule, words)
    denied = argv[argv.index("--disallowedTools") + 1].split(",")
    assert "Bash(uv run fin review confirm *)" in denied
    assert "disableAllHooks" not in " ".join(argv)


def test_a_plain_fin_command_can_still_be_allowed_once() -> None:
    command = "uv run fin status acme"
    assert not chat_args.is_decision(command)
    assert chat_args.once_rule("Bash", {"command": command}) == f"Bash({command})"

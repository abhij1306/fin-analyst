"""The user's decisions (`fin.decisions`): every command whose last word decides something is on
the list or named as run on the user's words, so a new kind cannot be forgotten; the web UI chat
refuses each one; the project hook asks before each one."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import typer.main

from fin.cli import app
from fin.decisions import DECIDING_WORDS, DECISIONS, ON_THE_USERS_WORDS
from fin.ui import chat_args
from tests.unit.test_command_coverage import commands

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "gate_guard.py"
NEW_KINDS = [
    "playbook confirm P-001",
    "playbook reject P-002",
    "playbook withdraw P-001 --words no",
    "profile confirm bank_v1",
    "metric confirm cash_conv --company acme",
    "metric withdraw cash_conv",
    "profile withdraw bank_v1",
    "measure withdraw tonnes",
    "template confirm health",
    "check confirm acme large_debits",
    "check withdraw acme large_debits",
    "measure reject tonnes",
    "adjust accept acme 1",
]


def gate_guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gate_guard", HOOK)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def every_command() -> set[tuple[str, ...]]:
    return {tuple(name.split()) for name in commands(typer.main.get_command(app), [])}


def test_every_deciding_command_is_a_decision_or_run_on_the_users_words() -> None:
    found = every_command()
    deciding = {c for c in found if c[-1] in DECIDING_WORDS}

    assert deciding == set(DECISIONS) | set(ON_THE_USERS_WORDS)
    assert not set(DECISIONS) & set(ON_THE_USERS_WORDS)


@pytest.mark.parametrize("command", NEW_KINDS)
def test_the_chat_refuses_each_decision(command: str) -> None:
    words = command.split()
    rule = f"Bash(uv run fin {' '.join(words[:2])} *)"

    assert chat_args.is_decision(f"uv run fin {command}")
    assert rule in chat_args.disallowed_tools()


@pytest.mark.parametrize("command", NEW_KINDS)
def test_the_hook_asks_before_each_decision(command: str) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": f'uv run fin "{command}"'}}

    output = gate_guard().decision(payload)

    assert output is not None
    assert output["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert "Only you take this decision" in output["hookSpecificOutput"]["permissionDecisionReason"]


@pytest.mark.parametrize(
    "command",
    ["uv run fin playbook list acme", "uv run fin check list acme", "uv run fin metric list"],
)
def test_the_hook_lets_reading_commands_pass(command: str) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}

    assert gate_guard().decision(payload) is None


def test_the_hook_asks_when_an_expansion_may_hide_a_decision() -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": "uv run fin check $VERB acme x"}}

    output = gate_guard().decision(payload)

    assert output is not None
    assert (
        "may take one of your decisions" in output["hookSpecificOutput"]["permissionDecisionReason"]
    )

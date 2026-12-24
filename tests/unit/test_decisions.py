"""The user's decisions (`fin.decisions`): every command whose last word decides something is on
the list, so a new kind cannot be forgotten; the project hook
asks before each one, `fin view apply` (the deal page's presses) included."""

from collections.abc import Iterator
from typing import Any

import pytest
import typer.main

from fin.cli import app
from fin.decisions import DECIDING_WORDS, DECISIONS
from tests.unit.test_gate_guard import gate_guard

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
    "adjust withdraw acme 1 --reason x",
    "view apply acme mapping-confirm:4,7",
    "delete acme --yes",
    "restore acme 20261223T101500Z-1a2b3c4d",
    "document delete acme 3",
    "map set acme --statement profit_and_loss --label x --account revenue",
    "fact correct acme 4 --value 1",
    "parser use llamaparse",
    "requests not-available acme ledger_vouchers FY24 --withdraw",
]


def commands(command: Any, prefix: list[str]) -> Iterator[str]:
    """Every command a user can run: each leaf, and a group that runs on its own."""
    subcommands = getattr(command, "commands", None)
    if subcommands is None:
        yield " ".join(prefix)
        return
    if prefix and command.invoke_without_command:
        yield " ".join(prefix)
    for name, sub in subcommands.items():
        yield from commands(sub, [*prefix, name])


def every_command() -> set[tuple[str, ...]]:
    return {tuple(name.split()) for name in commands(typer.main.get_command(app), [])}


def test_every_deciding_command_is_a_decision() -> None:
    found = every_command()
    deciding = {c for c in found if c[-1] in DECIDING_WORDS}

    assert deciding | {("map", "set"), ("playbook", "add")} == set(DECISIONS)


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

"""What the UI chat tells `claude -p` to do (docs/product.md, "Web UI").

The chat runs the installed Claude Code in the repo folder, with the user's own login, hooks on,
and never with bypassed permissions. The user's decisions are denied to Claude here (the buttons of
the screens are the only way to take them); `fin sql`, the deletions, the commands that record
what the user said or change a figure, and those that change fin itself ask
(`fin.decisions.ASKS`); every other `fin` command is the assistant's own work (a read or a
proposal) and runs without asking (UI-12). Every other permission request is shown in the chat.
"""

import json
import os
import re
import shlex
import shutil
from functools import cache

from fin.audit.errors import ChatUnavailable, UiActionInvalid
from fin.decisions import ASKS, DECISIONS, ON_THE_USERS_WORDS
from fin.decisions import GUIDANCE as USERS_DECISIONS

FIN_INVOCATIONS = ["fin", "uv run fin", "uv run python -m fin", "python -m fin"]
GUIDANCE = (
    "You are running inside the fin web UI. "
    + USERS_DECISIONS
    + " Those decisions are buttons on the UI screens: you cannot run those commands here. When "
    "one is due, say which screen has the button."
)
DECISION_RE = re.compile(
    r"\bfin\s+(?:" + "|".join(r"\s+".join(map(re.escape, c)) for c in DECISIONS) + r")\b"
)
RUNS_FIN = re.compile(r"\bfin\b")
SHELL_EXPANSION = re.compile(r"[$`]")
CHAINED = re.compile(r"[;|&\n]")
DECISION_FUNCTIONS = re.compile(r"\b(?:approve_gate|mark_fdd_findings|set_query_status)\b")
RULE_SAFE = re.compile(r"[^*()\\\n]+")
ONCE_TOOLS = {"Bash": "command", "Edit": "file_path", "Write": "file_path", "Read": "file_path"}
ONCE_RULE = re.compile(r"(?:Bash|Edit|Write|Read)\([^*()\\\n]+\)")


def disallowed_tools() -> list[str]:
    """The `--disallowedTools` rules: every decision command under each way of calling fin."""
    return [
        f"Bash({prefix} {' '.join(command)} *)"
        for prefix in FIN_INVOCATIONS
        for command in DECISIONS
    ]


ALLOWED_INVOCATIONS = ("fin", "uv run fin")


@cache
def agent_commands() -> tuple[str, ...]:
    """Every `fin` command that is not a decision, an ask or on the user's words (`fin.decisions`):
    the assistant's own work. A group with none of those is named whole (`map`), so the rules
    stay few; each rule names its command, so a decision cannot pass as another command."""
    import typer.main

    from fin.cli import app

    held = (*DECISIONS, *ASKS, *ON_THE_USERS_WORDS)
    out: list[str] = []
    for name, command in typer.main.get_command(app).commands.items():  # type: ignore[attr-defined]
        subs = getattr(command, "commands", None)
        leaves = [(name,)] if subs is None else _leaves(subs, (name,))
        mine = [leaf for leaf in leaves if not any(leaf[: len(h)] == h for h in held)]
        out += [name] if mine == leaves else [" ".join(leaf) for leaf in mine]
    return tuple(sorted(out))


def _leaves(subs: dict[str, object], path: tuple[str, ...]) -> list[tuple[str, ...]]:
    found: list[tuple[str, ...]] = []
    for name, command in subs.items():
        inner = getattr(command, "commands", None)
        found += _leaves(inner, (*path, name)) if inner is not None else [(*path, name)]
    return found


def permission_settings() -> str:
    """The `--settings` of a turn: each of `agent_commands` is allowed as `fin` and as
    `uv run fin`; `ASKS` and `ON_THE_USERS_WORDS` ask; the decisions are denied by
    `disallowed_tools`. Nothing but fin is allowed (UI-12)."""
    asks = [*ASKS, *ON_THE_USERS_WORDS]
    rules = {
        "allow": [f"Bash({p} {c} *)" for p in ALLOWED_INVOCATIONS for c in agent_commands()],
        "ask": [f"Bash({p} {' '.join(c)} *)" for p in FIN_INVOCATIONS for c in asks],
    }
    return json.dumps({"permissions": rules})


def is_decision(command: str) -> bool:
    """Whether a shell command is one of the user's decisions, or may be: one that names a
    decision anywhere in it (chained or not), runs fin with an expansion (`$`, a backtick) that
    could make one, or names a decision's service function. Such a command is never offered Allow
    once. A chain of reads (`;`, `&`, `|`, a newline) is not one, though it cannot be allowed
    once."""
    if RUNS_FIN.search(command) and SHELL_EXPANSION.search(command):
        return True
    if DECISION_FUNCTIONS.search(command):
        return True
    try:
        words = " ".join(shlex.split(command, posix=True))
    except ValueError:
        words = command
    return any(DECISION_RE.search(w) for w in (words, " ".join(command.split())))


def once_rule(tool: str, tool_input: dict[str, object]) -> str | None:
    """The `--allowedTools` rule that allows exactly this one call (Allow once), or None when it
    cannot be named exactly (other tools, or a value with a wildcard, bracket or backslash) or is a
    Bash command that chains commands or that `is_decision` takes for a decision."""
    key = ONCE_TOOLS.get(tool)
    value = tool_input.get(key) if key else None
    if not isinstance(value, str) or not RULE_SAFE.fullmatch(value):
        return None
    if tool == "Bash" and (is_decision(value) or CHAINED.search(value)):
        return None
    return f"{tool}({value})"


def checked_rule(rule: str) -> str:
    """A stored Allow once rule, only if it has the shape once_rule makes (E008 otherwise): the
    conversation file must not be able to hand claude anything else."""
    command = rule.removeprefix("Bash(")[:-1]
    if not ONCE_RULE.fullmatch(rule) or (
        rule.startswith("Bash(") and (is_decision(command) or CHAINED.search(command))
    ):
        raise UiActionInvalid(f"not a rule the chat can allow: {rule!r}")
    return rule


def locate() -> list[str]:
    """The command that starts Claude Code; E009 when it is not installed."""
    found = shutil.which("claude")
    if not found:
        raise ChatUnavailable(
            "Claude Code is not installed (no `claude` on the path): install it from "
            "https://claude.com/claude-code and log in"
        )
    return [found]


def api_key_set() -> bool:
    """ANTHROPIC_API_KEY would make Claude Code bill the API instead of the user's login."""
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def turn_argv(
    command: list[str], session: str, started: bool, once: str | None = None
) -> list[str]:
    """The argv of one turn. The prompt goes in on stdin. Never --bare (hooks and CLAUDE.md apply)
    and never a bypass mode: a request that is not allowed is denied, and the chat shows it."""
    argv = [
        *command,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--permission-mode",
        "default",
        "--resume" if started else "--session-id",
        session,
        "--disallowedTools",
        ",".join(disallowed_tools()),
        "--settings",
        permission_settings(),
        "--append-system-prompt",
        GUIDANCE,
    ]
    return [*argv, f"--allowedTools={checked_rule(once)}"] if once else argv

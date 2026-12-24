"""PreToolUse hook (Bash): ask the user before a command that takes one of the user's decisions
(`fin.decisions.DECISIONS`: a gate approved, an FDD finding marked final, a mapping, query or
adjustment decided, a company deleted, a backup restored and the rest) or runs `fin sql --write`.

Reads the hook payload (JSON) from stdin and prints a decision of "ask", so Claude Code asks the
user first; for anything else it prints nothing. The command is split into the commands the shell
runs (at `;`, `&`, `|`, brackets and line ends outside quotes), and each is read on its own:

- fin (`fin`, `python -m fin`, or a variable that may hold it) followed by the words of a decision;
- fin whose subcommand the text does not show, because a `$`, a backtick or xargs gives it, when
  what is shown could begin a decision (`fin gate $verb`, `xargs fin query`; not `fin status $co`);
- a command inside a quoted argument (`bash -c "fin gate approve ..."`), read the same way;
- Python code that names a gate approval or an FDD finding marked final.

For `fin view apply` the question names each row pressed on the deal page, with its cells, or says
that it changed since (`fin.view.presses`). `--help` and reads never ask. It guards an agent that
follows CLAUDE.md against a slip; a script file it runs is not read. `fin sql --write` refuses the
gate approvals and FDD findings tables on its own (E806). .claude/settings.json runs this with the
project's Python, and asks about every command when that cannot start. See docs/product.md §8.
"""

import json
import re
import shlex
import sys
from collections.abc import Iterator
from itertools import takewhile

from fin.audit.errors import FinError
from fin.decisions import DECISIONS
from fin.paths import data_dir
from fin.view.presses import described

SEPARATORS = ";&|()\n"
EXPANSION = re.compile(r"[$`]|\{\}")
PYTHON = re.compile(r"i?python[\d.]*|duckdb")
SHELLS = ("bash", "sh", "zsh", "eval")
CODE = (
    (
        re.compile(
            r"\bgate\b.*\bapprove\b|gate_approvals|approve_in|gates\.approve|approve_gate"
            r"|from fin\.diligence\.gates import",
        ),
        "Only you approve a diligence gate",
    ),
    (
        re.compile(
            r"\bfinding final\b|findings\.set_status|fin\.fdd\.findings"
            r"|from fin\.fdd import findings|mark_fdd_findings"
        ),
        "Only you mark an FDD finding final",
    ),
)
REASONS = {
    ("gate", "approve"): "Only you approve a diligence gate",
    ("fdd", "finding", "final"): "Only you mark an FDD finding final",
}
HIDDEN = (
    "This fin command expands a shell variable or command, so it may take one of your decisions"
)
DEPTH = max(len(words) for words in DECISIONS)


def segments(command: str) -> list[list[str]]:
    """The commands the shell would run, each as its words without quotes. Text the shell could
    not read either (an open quote, a here-document's prose) is split at spaces."""
    text = command.replace("\\\n", " ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SEPARATORS)
    lexer.whitespace, lexer.commenters, lexer.whitespace_split = " \t\r", "", True
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = re.sub(r"[\"'\\]", "", re.sub(rf"([{SEPARATORS}])", r" \1 ", text)).split(" ")
    out: list[list[str]] = [[]]
    for token in tokens:
        if token and not token.strip(SEPARATORS):
            out.append([])
        elif token:
            out[-1].append(token)
    return [words for words in out if words]


def program(word: str) -> str:
    """A word as the program it may name: `/usr/bin/bash` is bash."""
    return word.rsplit("/", 1)[-1].lower()


def fin_calls(words: list[str]) -> Iterator[tuple[list[str], bool]]:
    """Each place one command may call fin: the words after it (options left out, lower case) and
    whether the text says fin (else a variable may hold it)."""
    for i, word in enumerate(words):
        named = program(word) in ("fin", "fin.exe")
        if named or word.startswith(("$", "`")):
            given = " ".join(w for w in words[i + 1 :] if not w.startswith("-")).lower().split()
            yield given + (["{}"] if "xargs" in words[:i] else []), named


def asks(words: list[str]) -> str | None:
    """Why one command needs the user, or None."""
    if any(program(word) in SHELLS for word in words):
        inside = (reason_for(word) for word in words if " " in word.strip())
        if (reason := next(filter(None, inside), None)) is not None:
            return reason
    if "--help" in takewhile(lambda word: not word.startswith("#"), words):
        return None
    return next(filter(None, (_decides(words, *call) for call in fin_calls(words))), None)


def _decides(words: list[str], given: list[str], named: bool) -> str | None:
    """Why fin called with the words `given` needs the user, or None."""
    if given[:1] == ["restore"] and len(given) == 2:
        return None
    for decision in DECISIONS:
        if tuple(given[: len(decision)]) == decision:
            return REASONS.get(decision, "Only you take this decision")
    if not named:
        return None
    if given[:1] == ["sql"] and "--write" in words:
        return "This changes loaded data"
    shown = next((i for i, w in enumerate(given[:DEPTH]) if EXPANSION.search(w)), None)
    if shown is not None and any(d[:shown] == tuple(given[:shown]) for d in DECISIONS):
        return HIDDEN
    return None


def reason_for(command: str) -> str | None:
    """Why a command line needs the user, or None."""
    parts = segments(command)
    for words in parts:
        if (reason := asks(words)) is not None:
            return reason
    if any(PYTHON.fullmatch(program(word)) for words in parts for word in words):
        text = " ".join(re.sub(r"[\"'`\\]", "", command).split()).lower()
        return next((reason for pattern, reason in CODE if pattern.search(text)), None)
    return None


def pressed(command: str) -> str:
    """What the presses of a `fin view apply` say, a line each; "" for any other command."""
    out: list[str] = []
    for words in segments(command):
        if any(program(word) in SHELLS for word in words):
            out += [said for word in words if " " in word.strip() and (said := pressed(word))]
        elif "view" in words and "apply" in words[words.index("view") :]:
            company, *presses = words[words.index("apply") + 1 :] or [""]
            try:
                out += described(data_dir(), company, presses)
            except (FinError, OSError, ValueError, KeyError) as exc:
                out.append(f"the presses could not be read against the deal page: {exc}")
    return "\n".join(out)


def decision(payload: object) -> dict[str, object] | None:
    """The hook output for a payload: an "ask" decision, or None."""
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or (reason := reason_for(command)) is None:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": "\n".join(
                filter(None, (pressed(command), f"{reason}: {command}"))
            ),
        }
    }


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0
    output = decision(payload)
    if output is not None:
        sys.stdout.write(json.dumps(output) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

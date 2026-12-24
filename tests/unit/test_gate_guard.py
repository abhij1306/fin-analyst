"""The PreToolUse hook gate_guard.py, run the way Claude Code runs it (JSON on stdin) and, for the
commands that may hide a decision, in process."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "gate_guard.py"


def gate_guard() -> ModuleType:
    spec = importlib.util.spec_from_file_location("gate_guard", HOOK)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_hook(stdin: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def bash(command: str) -> str:
    return json.dumps(
        {
            "session_id": "sess-1",
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
    )


def test_approving_a_gate_asks_the_user() -> None:
    result = run_hook(bash("uv run fin gate approve bluepeak G2"))

    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": (
                "Only you approve a diligence gate: uv run fin gate approve bluepeak G2"
            ),
        }
    }


@pytest.mark.parametrize(
    "command",
    [
        'uv run fin gate "approve" bluepeak G1',
        "uv run fin 'gate' approve bluepeak G1",
        "uv run fin gate \\\n  approve bluepeak G1",
        "uv run fin GATE Approve bluepeak G1",
        "uv run fin.exe gate approve bluepeak G1",
        "uv run fin gate approve bluepeak G1 # --help",
        "python -m fin gate approve bluepeak G1",
        "uv run python -c \"from fin.cli import app; app(['gate', 'approve', 'bluepeak', 'G1'])\"",
        "uv run python -c \"from fin.diligence.gates import approve; approve(run, c, 'G1')\"",
        "uv run python -c \"from fin.diligence import gates; gates.approve(run, c, 'G1')\"",
        "uv run python -c \"import fin.diligence.gates as g; g.approve_in(run, ctx, 'G1')\"",
        'uv run fin sql bluepeak --write --sql "INSERT INTO gate_approvals VALUES (1)"',
    ],
)
def test_commands_that_look_like_a_gate_approval_ask(command: str) -> None:
    result = run_hook(bash(command))

    assert result.returncode == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "ask"


@pytest.mark.parametrize(
    "command",
    [
        "uv run fin fdd finding final bluepeak 3",
        "uv run fin fdd 'finding' final bluepeak 3 --undo",
        "uv run fin fdd FINDING \\\n  final bluepeak 3",
        'uv run python -c "from fin.fdd.findings import set_status"',
        'uv run python -c "from fin.fdd import findings; findings.set_status(r, c, [1])"',
        'uv run python -c "import fin.fdd.findings as f; f.set_status(r, c, [1])"',
        'uv run python -c "from fin.fdd import findings as f; f.set_status(r, c, [1])"',
    ],
)
def test_marking_an_fdd_finding_final_asks_the_user(command: str) -> None:
    result = run_hook(bash(command))

    assert result.returncode == 0
    reason = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
    assert reason.startswith("Only you mark an FDD finding final")


@pytest.mark.parametrize(
    "command",
    [
        "uv run fin gate status bluepeak",
        "uv run fin fdd finding list bluepeak",
        "uv run fin fdd finding propose bluepeak --title x",
        "uv run fin report bluepeak --drafts",
        "uv run fin review confirm --help",
        "uv run fin restore bluepeak",
        "uv run fin gate status bluepeak | grep -i approve",
        "uv run fin query list bluepeak > $S/close.txt",
        "uv run fin fdd finding list bluepeak | head -n $N",
        "for p in FY24 FY25; do uv run fin statements bluepeak --period $p; done",
        'uv run fin sql bluepeak --sql "SELECT * FROM gate_approvals"',
        'uv run fin query raise bluepeak --question "Did the $5 loan close? Please approve."',
        "grep -rn approve_gate src",
        "echo fin gate approved",
        'git commit -m "Fix the gate status output"',
        "uv run pytest tests/unit/test_gates.py",
        "ls",
    ],
)
def test_other_commands_pass_without_output(command: str) -> None:
    result = run_hook(bash(command))

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


@pytest.mark.parametrize(
    "stdin",
    [
        "not json",
        "",
        "[1, 2]",
        json.dumps({"tool_name": "Write", "tool_input": {"file_path": "/tmp/x"}}),
        json.dumps({"tool_input": {"command": 7}}),
        json.dumps({"tool_input": "fin gate approve bluepeak G1"}),
    ],
)
def test_malformed_input_passes_without_output(stdin: str) -> None:
    result = run_hook(stdin)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


EXPANDS = (
    "This fin command expands a shell variable or command, so it may take one of your decisions"
)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("a=approve; uv run fin gate $a acme G2", EXPANDS),
        ("uv run fin fdd finding `echo final` acme 3", EXPANDS),
        ("uv run fin $ARGS", EXPANDS),
        ('uv run fin fdd "$verb" acme 3', EXPANDS),
        ("uv run fin check $VERB acme x", EXPANDS),
        ("echo approve | xargs uv run fin query", EXPANDS),
        ("F='uv run fin'; $F gate approve acme G2", "Only you approve a diligence gate"),
        ('bash -c "cd /x && uv run fin delete acme --yes"', "Only you take this decision"),
        ("cd /x && $UV run fin query approve acme 1", "Only you take this decision"),
        ("for i in 1 2; do uv run fin query close acme $i; done", "Only you take this decision"),
        ("uv run fin review confirm acme 1-614 --netdebt", "Only you take this decision"),
        ("uv run fin review reject acme 3-40 52 --products", "Only you take this decision"),
        ('uv run fin sql acme --write --sql "UPDATE facts SET value = 1"', "This changes loaded"),
        (
            "uv run python -c 'from fin.services.gates import approve_gate'",
            "Only you approve a diligence gate: ",
        ),
        (
            "uv run python -c 'from fin.services.fdd import mark_fdd_findings'",
            "Only you mark an FDD finding final: ",
        ),
    ],
)
def test_the_hook_asks_for_a_decision_a_command_may_hide(command: str, reason: str) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}

    output = gate_guard().decision(payload)

    assert output is not None
    assert output["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert output["hookSpecificOutput"]["permissionDecisionReason"].startswith(reason)


def settings_command(project: Path) -> subprocess.CompletedProcess[str]:
    """The hook as .claude/settings.json runs it, by /bin/sh, for the project at `project`."""
    settings = json.loads((HOOK.parents[1] / "settings.json").read_text(encoding="utf-8"))
    command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    return subprocess.run(
        ["/bin/sh", "-c", command],
        input=bash("ls"),
        env={"CLAUDE_PROJECT_DIR": str(project), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_hook_asks_when_it_cannot_run_and_is_silent_when_it_can(tmp_path: Path) -> None:
    project = tmp_path / "fin analyst"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "hooks").symlink_to(HOOK.parent)

    broken = settings_command(project)
    (project / ".venv").symlink_to(Path(sys.prefix))
    works = settings_command(project)

    asked = json.loads(broken.stdout)["hookSpecificOutput"]
    assert (broken.returncode, asked["permissionDecision"]) == (0, "ask")
    assert (works.returncode, works.stdout, works.stderr) == (0, "", "")


def test_a_press_is_asked_about_even_when_the_page_cannot_be_read() -> None:
    result = run_hook(bash('uv run fin view apply no-such-company "gate-approve:G2@0123456789ab"'))

    asked = json.loads(result.stdout)["hookSpecificOutput"]
    assert asked["permissionDecision"] == "ask"
    assert asked["permissionDecisionReason"].startswith(
        "gate-approve:G2@0123456789ab: changed since it was pressed, fin will refuse it\n"
        "Only you take this decision: "
    )
    unread = run_hook(bash("uv run fin view apply acme gate-approve:G2"))
    assert "the presses could not be read against the deal page: E008" in unread.stdout

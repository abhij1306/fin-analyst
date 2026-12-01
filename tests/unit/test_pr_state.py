"""tools/pr_state.mjs: what a PR waits on after a push. GitHub runs no CI on a conflicting PR, so
that is said first, with the next step; otherwise the CI runs of its head commit, or that there is
none yet."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = (Path(__file__).resolve().parents[2] / "tools" / "pr_state.mjs").as_uri()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
SHA = "0123456789abcdef"


def describe(pr: dict[str, str], runs: list[dict[str, object]]) -> list[str]:
    code = (
        f"import {{ describe }} from {json.dumps(SCRIPT)};"
        f"console.log(JSON.stringify(describe({json.dumps(pr)}, {json.dumps(runs)})))"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True
    )
    return json.loads(run.stdout)


def pr(mergeable: str, state: str = "OPEN") -> dict[str, str]:
    return {"number": "7", "state": state, "mergeable": mergeable, "headRefOid": SHA}


RUN = {
    "databaseId": 42,
    "workflowName": "CI",
    "status": "completed",
    "conclusion": "failure",
    "url": "https://example.invalid/runs/42",
}


def test_a_conflicting_pr_says_no_ci_runs_and_the_next_step_even_with_an_old_run() -> None:
    assert describe(pr("CONFLICTING"), [RUN]) == [
        "#7 CONFLICTING: GitHub runs no CI on it. Rebase onto origin/main, run "
        "node tools/check_changed.mjs, push with --force-with-lease"
    ]


def test_the_runs_of_the_head_commit_are_named() -> None:
    running = RUN | {"databaseId": 43, "status": "in_progress", "conclusion": ""}
    assert describe(pr("MERGEABLE"), [RUN, running]) == [
        "CI run 42: completed failure https://example.invalid/runs/42",
        "CI run 43: in_progress https://example.invalid/runs/42",
    ]


def test_no_run_yet_and_a_merge_state_still_unknown() -> None:
    assert describe(pr("MERGEABLE"), []) == ["#7: no CI run for 0123456 yet"]
    assert describe(pr("UNKNOWN"), []) == [
        "#7: no CI run for 0123456 yet: GitHub has not yet worked out whether it merges; "
        "ask again in a minute"
    ]


def test_a_merged_pr_says_so() -> None:
    assert describe(pr("UNKNOWN", "MERGED"), []) == ["#7 is merged"]

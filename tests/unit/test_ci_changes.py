"""tools/ci_changes.mjs decides which CI jobs a PR's changed files can affect: Markdown and docs/
alone run only lint and the docs job; code always runs the test groups."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "ci_changes.mjs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def classify(*files: str) -> dict[str, str]:
    run = subprocess.run(
        ["node", str(SCRIPT)], input="\n".join(files), capture_output=True, text=True, check=True
    )
    return dict(line.split("=") for line in run.stdout.split())


def test_docs_only_skips_the_code_jobs() -> None:
    assert classify("docs/product.md", "CLAUDE.md", ".claude/commands/ask.md") == {
        "code": "false",
        "docs": "true",
        "install": "false",
        "pdf": "false",
    }


@pytest.mark.parametrize(
    "path",
    [
        "src/fin/cli/core.py",
        "tests/fixtures/report/kestrel_narrative.md",
        "templates/report/health.qmd",
        "mock/EXPECTED.md",
        "dashboards/pages/index.md",
        "pyproject.toml",
        "tools/check_comments.mjs",
    ],
)
def test_anything_outside_the_docs_runs_the_test_groups(path: str) -> None:
    assert classify("docs/product.md", path)["code"] == "true"


@pytest.mark.parametrize(
    "path", ["install.sh", "pyproject.toml", "uv.lock", ".github/workflows/ci.yml"]
)
def test_the_install_check_runs_when_the_install_changes(path: str) -> None:
    assert classify(path)["install"] == "true"


def test_the_install_check_skips_a_source_change() -> None:
    assert classify("src/fin/metrics.py")["install"] == "false"


@pytest.mark.parametrize(
    "path",
    [
        "src/fin/extract/docling_run.py",
        "src/fin/services/addon.py",
        "uv.lock",
        "tests/synthetic_pdf.py",
    ],
)
def test_the_pdf_addon_jobs_run_when_the_addon_changes(path: str) -> None:
    assert classify(path)["pdf"] == "true"


def test_an_empty_change_list_runs_everything() -> None:
    assert classify() == {"code": "true", "docs": "false", "install": "true", "pdf": "true"}


def test_all_runs_everything() -> None:
    run = subprocess.run(["node", str(SCRIPT), "--all"], capture_output=True, text=True, check=True)
    assert run.stdout.split() == ["code=true", "docs=false", "install=true", "pdf=true"]

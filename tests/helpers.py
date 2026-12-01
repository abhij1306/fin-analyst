"""What many tests share: a run record for a data folder and the `fin` command line runner."""

from pathlib import Path

from typer.testing import CliRunner, Result

from fin.audit.logger import Run
from fin.cli import app

runner = CliRunner()


def run(root: Path) -> Run:
    """A run record of the data folder `root`, as a command makes one."""
    return Run("test", {}, root)


def fin(*args: str) -> Result:
    """`fin <args>` through the command line, its result kept whatever the exit code."""
    return runner.invoke(app, list(args))


def fin_output(*args: str, code: int = 0) -> str:
    """The output of `fin <args>`, which must exit with `code`."""
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output

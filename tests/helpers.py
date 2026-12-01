"""What many tests share: a run record for a data folder, the `fin` command line runner and reads of
company acme's database."""

from pathlib import Path
from typing import Any

from typer.testing import CliRunner, Result

from fin.audit.logger import Run
from fin.cli import app
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.paths import company_db_path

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


def rows(root: Path, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    """The rows `sql` reads from company acme's database, as tuples."""
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql, list(params)).fetchall()


def query(root: Path, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    """The rows `sql` reads from company acme's database, as dicts."""
    with connect(company_db_path(root, "acme")) as con:
        return fetch_dicts(con, sql, params or [])

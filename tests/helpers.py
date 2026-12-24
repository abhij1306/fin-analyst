"""What many tests share: a run record for a data folder, the `fin` command line runner and its
plain error text, and reads and writes of a company's database (acme's unless named)."""

import csv
import re
from pathlib import Path
from typing import Any

from typer.testing import CliRunner, Result

from fin.actor import USER
from fin.audit.logger import Run
from fin.cli import app
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.evals.golden import COLUMNS, golden_path
from fin.paths import audit_db_path, company_db_path
from fin.playbook.entries import NewEntry
from fin.playbook.rules_forensic import FORENSIC_RULES
from fin.services import playbook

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


def plain(output: str) -> str:
    """A usage error's text without the colour codes, panel border and line wrapping Typer adds
    (CI's terminal is coloured and may be narrower)."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", output).replace("\N{BOX DRAWINGS LIGHT VERTICAL}", " ")
    return " ".join(text.split())


def rows(root: Path, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    """The rows `sql` reads from company acme's database, as tuples."""
    return rows_in(root, "acme", sql, *params)


def rows_in(root: Path, company: str, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    """The rows `sql` reads from `company`'s database, as tuples."""
    with connect(company_db_path(root, company)) as con:
        return con.execute(sql, list(params)).fetchall()


def in_findings(root: Path, values: tuple[str, ...]) -> list[str]:
    """The `values` that appear anywhere in the company's findings or, once a run has finished,
    the audit log's findings."""
    text = repr(rows(root, "SELECT * FROM findings"))
    if audit_db_path(root).is_file():
        with connect(audit_db_path(root)) as con:
            text += repr(con.execute("SELECT * FROM findings").fetchall())
    return [v for v in values if v in text]


def query(root: Path, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
    """The rows `sql` reads from company acme's database, as dicts."""
    with connect(company_db_path(root, "acme")) as con:
        return fetch_dicts(con, sql, params or [])


def execute(root: Path, sql: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
    """Run `sql` on company acme's database with a write connection; the rows it returns."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        return con.execute(sql, args or []).fetchall()


def write_golden(root: Path, lines: list[Any]) -> None:
    """Write company acme's golden set: the header, then `lines`."""
    path = golden_path(root, "acme")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        writer.writerows(lines)


def set_rule(root: Path, scope: str, rule: str, value: str) -> None:
    """The user states a playbook rule's value (`fin playbook add --rule`) for `scope` ("all" or a
    company, for its open engagement)."""
    new = NewEntry(f"{rule} is {value}", f"take {rule} as {value}", "other", scope, rule, value)
    done = playbook.add_entry(root, new, via="cli", actor=USER)
    assert done.ok, done


FORENSIC_DEFAULTS = {rule.name: rule.default for rule in FORENSIC_RULES}


def last_run_id(root: Path) -> str:
    """The run_id of the command run last, from its log (a run that ends well prints none)."""
    return max((root / "logs").glob("*/*.jsonl"), key=lambda path: path.stat().st_mtime_ns).stem

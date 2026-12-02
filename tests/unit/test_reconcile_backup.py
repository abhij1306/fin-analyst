"""`fin reconcile <co>` with every reconciliation (`fin.reconcile.run_all`): the company database is
backed up once, before the first reconciliation, so restoring the backup gives the database as it
was before the command; each reconciliation and saved check is its own transaction, so a check
refused with E721 leaves the others stored. On the mock company (tests/unit/forensic_mock.py)."""

import shutil
from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import SavedCheckFailed
from fin.checks import decide, propose
from fin.db.conn import connect
from fin.paths import backups_dir, company_db_path
from fin.reconcile import run_all
from tests.helpers import run
from tests.unit import forensic_mock as fm

pytestmark = pytest.mark.timeout(240)
CO = fm.COMPANY
SIDE = (
    "SELECT s.period, e.ledger, {0} AS amount FROM ledger_entries e JOIN source_files s "
    "USING (file_id) WHERE s.period = 'FY25' GROUP BY ALL"
)
BREAKS_ON_NOTES = (
    "CAST(CASE WHEN EXISTS (SELECT 1 FROM notes) THEN 'x' ELSE '1' END AS INTEGER) * sum(e.debit)"
)
RUNS = "SELECT name, count(*) FROM recon_runs GROUP BY name ORDER BY name"


def compare_check(root: Path, name: str, left: str) -> None:
    propose(run(root), CO, name, form="compare", definition=f"{name}: debits against credits",
            sql=None, left=SIDE.format(left), right=SIDE.format("sum(e.credit)"), key="ledger",
            tolerance="0", every_company=False, actor=CLAUDE)  # fmt: skip
    decide(run(root), CO, name, "confirmed", actor=USER)


def stored(path: Path) -> dict[str, int]:
    with connect(path) as con:
        return dict(con.execute(RUNS).fetchall())  # type: ignore[arg-type]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    built = fm.build(tmp_path / "data", ("FY25",))
    compare_check(built, "debits_vs_credits", "sum(e.debit)")
    compare_check(built, "breaks_on_notes", BREAKS_ON_NOTES)
    with connect(company_db_path(built, CO), write=True) as con:
        con.execute("INSERT INTO notes VALUES (1, 'a note', 'note.md')")
    return built


def test_the_backup_holds_the_database_from_before_the_command_and_a_refusal_keeps_the_rest(
    root: Path, tmp_path: Path
) -> None:
    database = company_db_path(root, CO)
    before = tmp_path / "before.duckdb"
    shutil.copy2(database, before)
    command = run(root)

    with pytest.raises(SavedCheckFailed, match="check:breaks_on_notes"):
        run_all(command, CO, None)

    assert stored(database) == {"check:debits_vs_credits": 1, "gl_vs_tb": 1}
    backup = backups_dir(root) / command.run_id / "companies" / f"{CO}.duckdb"
    assert sorted(p.name for p in backup.parent.iterdir()) == [f"{CO}.duckdb"]
    assert backup.read_bytes() == before.read_bytes()
    shutil.copy2(backup, database)
    assert stored(database) == {}
    assert database.read_bytes() == before.read_bytes()

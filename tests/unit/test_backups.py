"""Backups and the way back (`fin.backup`, `fin.restore`): a run keeps a copy only of what it
changed, old copies go, a full disk leaves no half copy and is named, a damaged database names its
backup, and `fin restore` puts one back."""

import errno
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

import fin.backup
from fin.actor import USER
from fin.audit.errors import DatabaseDamaged, DiskFull
from fin.audit.logger import Run
from fin.backup import DELETED, KEEP_LATEST, backup, copies, prune
from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.doctor import check_backups
from fin.paths import audit_db_path, company_db_path
from fin.services import decisions
from tests.engagement_root import new_folder

runner = CliRunner()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = new_folder(tmp_path / "data folder")
    ensure_database(audit_db_path(root), "audit")
    ensure_database(company_db_path(root, "acme"), "company")
    (root / "logs").mkdir(exist_ok=True)
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def fin_ok(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def noted(root: Path) -> list[str]:
    with connect(company_db_path(root, "acme")) as con:
        return [
            text for (text,) in con.execute("SELECT section FROM notes ORDER BY section").fetchall()
        ]


def note(text: str) -> None:
    fin_ok("sql", "acme", "--write", "--sql", f"INSERT INTO notes VALUES (1, '{text}', 'n.md')")


def test_a_refused_or_unchanged_run_keeps_no_backup(root: Path) -> None:
    refused = decisions.set_query_status(root, "acme", [7], "approved", via="cli", actor=USER)
    fin_ok("sql", "acme", "--write", "--sql", "DELETE FROM notes WHERE doc_id = 99")

    assert not refused.ok
    assert copies(company_db_path(root, "acme")) == []


def test_a_run_that_changes_data_keeps_the_database_as_it_was(root: Path) -> None:
    note("first")

    [copy] = copies(company_db_path(root, "acme"))
    with connect(copy) as con:
        assert con.execute("SELECT count(*) FROM notes").fetchall() == [(0,)]


def test_old_backups_go_and_removed_files_stay(root: Path) -> None:
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)
    folder = root / "backups"

    def made(when: datetime, what: str) -> str:
        name = f"{when:%Y%m%dT%H%M%SZ}-aa"
        (folder / name / what).parent.mkdir(parents=True, exist_ok=True)
        (folder / name / what).touch()
        return name

    acme = "companies/acme.duckdb"
    today = [made(now - timedelta(minutes=m), acme) for m in range(25)]
    yesterday = [made(now - timedelta(days=1, minutes=m), acme) for m in range(2)]
    old = made(now - timedelta(days=40), acme)
    other = made(now - timedelta(days=41), "companies/bolt.duckdb")
    removed = made(now - timedelta(days=42), acme)
    (folder / removed / "archive").mkdir()
    deleted = made(now - timedelta(days=43), acme)
    (folder / deleted / DELETED).touch()

    assert set(prune(root, now)) == {*today[KEEP_LATEST:], yesterday[1], old}
    kept = {*today[:KEEP_LATEST], yesterday[0], other, removed, deleted}
    assert {p.name for p in folder.iterdir()} == kept


def test_a_full_disk_leaves_no_half_copy_and_says_so(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def half(source: Path, target: Path) -> None:
        target.write_bytes(b"half")
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(fin.backup, "clone", half)

    with pytest.raises(DiskFull, match="the disk is full"):
        backup(root, company_db_path(root, "acme"), Run("x", {}, root))

    assert list((root / "backups").iterdir()) == []


def test_restore_goes_back_and_can_be_undone(root: Path) -> None:
    note("first")
    note("second")
    listed = json.loads(fin_ok("restore", "acme", "--json"))
    assert [b["before"] for b in listed] == ["fin sql", "fin sql"]

    said = fin_ok("restore", "acme", listed[0]["run_id"])

    assert noted(root) == ["first"]
    undo = said.split("`fin restore acme ")[1].split("`")[0]
    fin_ok("restore", "acme", undo)
    assert noted(root) == ["first", "second"]


def test_restore_refuses_a_run_with_no_backup(root: Path) -> None:
    result = runner.invoke(app, ["restore", "acme", "../../etc"])

    assert result.exit_code == 2
    assert "E008" in result.output


def test_restore_brings_a_deleted_company_back_with_its_files(root: Path) -> None:
    (root / "inbox" / "acme").mkdir(parents=True)
    (root / "inbox" / "acme" / "tb.xlsx").write_bytes(b"file")
    note("kept")
    fin_ok("delete", "acme", "--yes")
    assert not company_db_path(root, "acme").exists()
    assert len(list((root / "backups").glob(f"*/{DELETED}"))) == 1

    [latest, *_] = json.loads(fin_ok("restore", "acme", "--json"))
    fin_ok("restore", "acme", latest["run_id"])

    assert noted(root) == ["kept"]
    assert (root / "inbox" / "acme" / "tb.xlsx").read_bytes() == b"file"


@pytest.mark.parametrize("damage", ["header", "short"])
def test_a_damaged_database_names_its_backup_and_restore_mends_it(root: Path, damage: str) -> None:
    note("first")
    note("second")
    path = company_db_path(root, "acme")
    ensure_database(company_db_path(root, "bolt"), "company")
    with path.open("r+b") as handle:
        if damage == "header":
            handle.write(b"x" * 4096)
        else:
            handle.truncate(path.stat().st_size // 2)
    [newest, _] = copies(path)

    with pytest.raises(DatabaseDamaged, match=newest.parents[1].name), connect(path):
        pass
    every = runner.invoke(app, ["status"])
    assert every.exit_code == 1
    assert "bolt" in every.stdout
    assert "fin restore acme" in every.stderr

    fin_ok("restore", "acme", newest.parents[1].name)
    assert noted(root) == ["first"]


def test_doctor_shows_what_the_backups_take(root: Path) -> None:
    note("first")

    assert check_backups(root).detail.startswith("1 backup, ")
    assert "MB" in check_backups(root).detail

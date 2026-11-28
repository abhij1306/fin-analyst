"""A statement-side decision (accept a finding, map a label) backs up what it changes to
`backups/<run_id>/` first, as `fin sql --write` and the diligence decisions do."""

from pathlib import Path

import pytest

from fin.actor import USER
from fin.audit.logger import Run
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, backups_dir, company_db_path, dictionary_db_path
from fin.services import decisions


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at, period_end) VALUES (1, 'ar.xlsx', 's', 1, "
            "'FY24', 'standalone', 'held', 'a', 'r', now(), DATE '2024-03-31')"
        )
        con.execute(
            "INSERT INTO findings (doc_id, file_name, check_name, finding, status, run_id, "
            "recorded_at, status_run_id, status_at) VALUES (1, 'ar.xlsx', 'cross_document', "
            "'differ', 'open', 'r', now(), 'r', now())"
        )
    return root


def backed_up(root: Path, run_id: str) -> set[str]:
    folder = backups_dir(root) / run_id
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*.duckdb")}


def test_accepting_a_finding_backs_up_the_company_database_first(root: Path) -> None:
    done = decisions.accept_findings(root, "acme", [1], via="cli", actor=USER)

    assert done.ok, done.lines
    assert backed_up(root, done.run_id) == {"companies/acme.duckdb"}
    with connect(backups_dir(root) / done.run_id / "companies" / "acme.duckdb") as con:
        assert con.execute("SELECT status FROM findings").fetchone() == ("open",)


def test_mapping_a_label_backs_up_the_company_database_and_the_dictionary(root: Path) -> None:
    key = ("profit_and_loss", "", "Sundry receipts")
    done = decisions.set_mapping(root, "acme", key, "other_income", via="cli", actor=USER)

    assert done.ok, done.lines
    assert backed_up(root, done.run_id) == {"companies/acme.duckdb", "shared/dictionary.duckdb"}

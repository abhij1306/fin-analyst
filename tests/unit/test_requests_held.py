"""The request list's held statements (UI-20). Synthetic rows only."""

import shutil
from pathlib import Path

import pytest

from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence.requests import format_item, held
from fin.paths import audit_db_path, company_db_path


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The audit and company databases, made once: making a schema is the slow part."""
    made = tmp_path_factory.mktemp("made") / "data"
    ensure_database(audit_db_path(made), "audit")
    ensure_database(company_db_path(made, "corvane"), "company")
    return made


@pytest.fixture
def root(made: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    shutil.copytree(made, root)
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def hold(root: Path, name: str, sha256: str, year: str) -> None:
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at) VALUES (?, ?, 1, ?, 'standalone', 'held', 'a', "
            "'r0', ?)",
            [name, sha256, year, utcnow()],
        )


def test_the_request_list_names_a_held_statements_file(root: Path) -> None:
    hold(root, "report_fy25.pdf", "d" * 64, "FY25")
    with connect(company_db_path(root, "corvane")) as con:
        assert held(con, ["FY25"]) == ["report_fy25.pdf"]
        assert held(con, ["FY24"]) == []
    row = {"item": "audited", "status": "partly", "priority": "high", "due_date": None,
           "title": "Audited statements", "missing_periods": ["FY25"], "files": ["fy24.xlsx"],
           "tables": [], "held": ["report_fy25.pdf"]}  # fmt: skip
    assert "held, its findings wait for the user: report_fy25.pdf" in format_item(row)

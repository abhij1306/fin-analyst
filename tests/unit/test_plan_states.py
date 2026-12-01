"""Data-room plan states (UI-11, UI-13), a job that did part of its work (UI-10) and the request
list's held statements (UI-20). Synthetic rows only."""

import hashlib
import shutil
import time
from pathlib import Path

import pytest

from fin.audit.errors import DataroomRowInvalid
from fin.audit.logger import Run
from fin.dataroom.load import use_copy, waiting
from fin.dataroom.scan import awaiting_approval, format_plan, plan_of
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence.requests import format_item, held
from fin.paths import audit_db_path, company_db_path
from fin.services.jobs import Jobs, list_jobs
from fin.services.result import Done, Refused

BANK = "icici_fy25.xlsx"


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


def add_row(root: Path, path: str, kind: str, sha256: str, duplicates: list[str]) -> None:
    room = root.parent / "room"
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO dataroom_files (sha256, folder, path, location, kind, duplicates, "
            "approved, run_id, scanned_at) VALUES (?, ?, ?, ?, ?, ?, true, 'r0', ?)",
            [sha256, str(room), path, str(room / path), kind, duplicates, utcnow()],
        )


def hold(root: Path, name: str, sha256: str, year: str) -> None:
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at) VALUES (?, ?, 1, ?, 'standalone', 'held', 'a', "
            "'r0', ?)",
            [name, sha256, year, utcnow()],
        )


def plan(root: Path):
    with connect(company_db_path(root, "corvane")) as con:
        return plan_of(con)


def test_a_held_document_is_held_in_the_plan_and_not_loaded_again(root: Path) -> None:
    add_row(root, "02_audit/report_fy25.pdf", "statements", "a" * 64, [])
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute("UPDATE dataroom_files SET status = 'loaded', outcome = 'held as doc_id 1'")
    hold(root, "report_fy25.pdf", "a" * 64, "FY25")
    [row] = plan(root)
    assert (row.status, row.in_store) == ("held", True)
    assert waiting([row]) == [] and awaiting_approval([row]) == []
    assert "held as doc_id 1" in format_plan("corvane", [row])


def test_a_diligence_row_says_it_needs_an_open_engagement(root: Path) -> None:
    add_row(root, "03_bank/" + BANK, "bank", "b" * 64, [])
    add_row(root, "01_company/fs_fy25.xlsx", "statements", "c" * 64, [])
    bank, statements = plan(root)
    assert (bank.needs_engagement, statements.needs_engagement) == (True, False)
    assert "needs an open engagement" in format_plan("corvane", [bank])
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    assert not plan(root)[0].needs_engagement


def test_the_user_chooses_which_copy_of_a_duplicate_is_the_source(root: Path) -> None:
    room = root.parent / "room"
    (room / "03_bank").mkdir(parents=True)
    (room / "03_bank" / BANK).write_bytes(b"same bytes")
    sha = hashlib.sha256(b"same bytes").hexdigest()
    add_row(root, "01_company/bank/" + BANK, "bank", sha, ["03_bank/" + BANK])
    run = Run("dataroom source", {}, root)
    with pytest.raises(DataroomRowInvalid, match="not one of its duplicates"):
        use_copy(run, "corvane", 1, "elsewhere/" + BANK)
    row = use_copy(run, "corvane", 1, "03_bank/" + BANK)
    assert (row.path, row.duplicates) == ("03_bank/" + BANK, ["01_company/bank/" + BANK])
    assert row.location == str(room / "03_bank" / BANK)


def test_a_job_that_did_part_of_its_work_is_partial(root: Path) -> None:
    def part(root: Path, company: str, *, progress) -> Refused:
        return Refused(None, "done, but not all of it", "r1", 1, ("a.xlsx: loaded",))

    def whole(root: Path, company: str, *, progress) -> Done:
        return Done(["loaded"], "r2")

    jobs = Jobs(root, {"ingest": part, "export": whole})
    jobs.submit("corvane", "ingest", {})
    for _ in range(100):
        found = list_jobs(root, "corvane")
        if found and found[0]["state"] not in ("queued", "running"):
            break
        time.sleep(0.1)
    assert found[0]["state"] == "partial"
    assert Refused(None, "x").partial and not Refused("E201", "x").partial and not Done.partial


def test_the_request_list_names_a_held_statements_file(root: Path) -> None:
    hold(root, "report_fy25.pdf", "d" * 64, "FY25")
    with connect(company_db_path(root, "corvane")) as con:
        assert held(con, ["FY25"]) == ["report_fy25.pdf"]
        assert held(con, ["FY24"]) == []
    row = {"item": "audited", "status": "partly", "priority": "high", "due_date": None,
           "title": "Audited statements", "missing_periods": ["FY25"], "files": ["fy24.xlsx"],
           "held": ["report_fy25.pdf"]}  # fmt: skip
    assert "held, its findings wait for the user: report_fy25.pdf" in format_item(row)

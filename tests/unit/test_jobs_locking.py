"""UI-14: a page that reads a company database while a background job wants to write it delays the
job and never fails it. A job whose database stays in use past its budget is refused with E501, says
so, and runs again with nothing lost."""

import threading
import time
from pathlib import Path
from typing import Any

import pytest

import fin.services.jobs
from fin.db.conn import LockRetry, connect
from fin.paths import company_db_path
from fin.services.jobs import STILL_LOCKED, Jobs, list_jobs
from fin.services.result import ActionResult, Progress, perform
from tests.engagement_root import engagement_root

PAGE_BUDGET = 0.2 + 0.4 + 0.8 + 1.6


def write_a_row(root: Path, company: str, *, progress: Progress) -> ActionResult:
    """A job's work: one write to the company database, as an audited run."""

    def body(run: Any) -> list[str]:
        with connect(company_db_path(root, company), write=True) as con:
            con.execute("CREATE TABLE IF NOT EXISTS job_marks (n INTEGER)")
            con.execute("INSERT INTO job_marks VALUES (1)")
            (count,) = con.execute("SELECT count(*) FROM job_marks").fetchone() or (0,)
        return [f"{count} marks"]

    return perform(root, "test job", {"company": company}, body)


def settled(root: Path, count: int, seconds: float = 120) -> list[dict[str, Any]]:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        jobs = list_jobs(root, "acme")
        if len(jobs) == count and all(j["state"] not in ("queued", "running") for j in jobs):
            return jobs
        time.sleep(0.1)
    raise AssertionError(f"jobs did not settle: {list_jobs(root, 'acme')}")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def test_a_job_started_while_a_page_reads_the_database_finishes(root: Path) -> None:
    page = connect(company_db_path(root, "acme"))
    page.__enter__()
    closer = threading.Timer(PAGE_BUDGET + 0.5, lambda: page.__exit__(None, None, None))
    closer.start()
    Jobs(root, {"write": write_a_row}).submit("acme", "write", {})
    [job] = settled(root, 1)
    closer.join()
    assert (job["state"], job["code"], job["lines"]) == ("done", None, ["1 marks"])


def test_a_job_that_still_cannot_open_says_so_and_runs_again(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fin.services.jobs, "JOB_RETRY", LockRetry(attempts=8, base_delay=0.05))
    jobs = Jobs(root, {"write": write_a_row})
    with connect(company_db_path(root, "acme")):
        jobs.submit("acme", "write", {})
        [refused] = settled(root, 1)
    jobs.submit("acme", "write", {})
    again, _ = settled(root, 2)
    db = company_db_path(root, "acme")
    assert (refused["state"], refused["code"], refused["lines"]) == (
        "refused",
        "E501",
        [
            f"{db} is locked by another process or connection; gave up after 8 attempts",
            STILL_LOCKED,
        ],
    )
    assert (again["state"], again["lines"]) == ("done", ["1 marks"])

"""Background jobs (fin.services.jobs, SPEC-02 PR 3): one worker runs them in order with a progress
line; a refusal or a defect is recorded and the next job still runs; jobs a stopped server left are
interrupted at the next start, and a job a dead worker left running is failed by the next job
(the screen: test_ui_jobs.py)."""

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from fin.db.conn import connect, utcnow
from fin.paths import audit_db_path
from fin.services.jobs import LEFT_RUNNING, Jobs, list_jobs
from fin.services.result import ActionResult, Done, Progress, Refused
from tests.engagement_root import engagement_root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def wait_for(root: Path, done: Any, seconds: float = 60) -> list[dict[str, Any]]:
    """The jobs once done(jobs) is true; fails after `seconds`."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        jobs = list_jobs(root, "acme")
        if done(jobs):
            return jobs
        time.sleep(0.2)
    raise AssertionError(f"jobs did not get there: {list_jobs(root, 'acme')}")


def settled(jobs: list[dict[str, Any]]) -> bool:
    return all(job["state"] not in ("queued", "running") for job in jobs)


def test_a_job_shows_its_progress_and_the_next_one_waits(root: Path) -> None:
    release, half_way = threading.Event(), threading.Event()

    def slow(root: Path, company: str, *, progress: Progress) -> ActionResult:
        progress("half way")
        half_way.set()
        assert release.wait(60)
        return Done([f"did it for {company}"], "run-1")

    jobs = Jobs(root, {"slow": slow})
    first = jobs.submit("acme", "slow", {})
    second = jobs.submit("acme", "slow", {})
    assert half_way.wait(60)
    states = list_jobs(root, "acme")
    assert [(j["job_id"], j["state"]) for j in states] == [(second, "queued"), (first, "running")]
    release.set()
    finished = wait_for(root, settled)
    assert [(j["state"], j["lines"], j["run_id"]) for j in finished] == [
        ("done", ["did it for acme"], "run-1")
    ] * 2


def test_a_refusal_and_a_defect_are_recorded_and_the_next_job_still_runs(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threading, "excepthook", lambda args: None)

    def refuse(root: Path, company: str, *, progress: Progress) -> ActionResult:
        return Refused("E801", "gate G2 is not approved", "run-2")

    def boom(root: Path, company: str, *, progress: Progress) -> ActionResult:
        raise RuntimeError("a defect")

    def fine(root: Path, company: str, *, progress: Progress) -> ActionResult:
        return Done(["ok"], "run-3")

    jobs = Jobs(root, {"refuse": refuse, "boom": boom, "fine": fine})
    for action in ("refuse", "boom", "fine"):
        jobs.submit("acme", action, {})
    finished = wait_for(root, lambda js: len(js) == 3 and settled(js))
    assert [(j["state"], j["code"], j["lines"]) for j in reversed(finished)] == [
        ("refused", "E801", ["gate G2 is not approved"]),
        ("failed", "E012", ["unexpected RuntimeError: a defect"]),
        ("done", None, ["ok"]),
    ]


def test_an_unknown_job_is_e008_and_nothing_is_queued(root: Path) -> None:
    jobs = Jobs(root, {})
    with pytest.raises(Exception, match="unknown job") as raised:
        jobs.submit("acme", "nope", {})
    assert getattr(raised.value, "code", None) == "E008"
    assert list_jobs(root, "acme") == []


def add_job(root: Path, state: str) -> None:
    with connect(audit_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO jobs (company, action, arguments, state, queued_at) "
            "VALUES ('acme', 'export', '{}', ?, ?)",
            [state, utcnow()],
        )


def test_jobs_a_stopped_server_left_are_interrupted_at_the_next_start(root: Path) -> None:
    for state in ("done", "running", "queued"):
        add_job(root, state)
    assert Jobs(root, {}).recover() == 2
    assert [j["state"] for j in list_jobs(root, "acme")] == ["interrupted", "interrupted", "done"]


def test_without_an_audit_database_there_is_nothing_to_recover(tmp_path: Path) -> None:
    assert Jobs(tmp_path, {}).recover() == 0
    assert list_jobs(tmp_path, "acme") == []


def fine(root: Path, company: str, *, progress: Progress) -> ActionResult:
    return Done(["ok"], "run-ok")


def test_a_job_a_dead_worker_left_running_is_failed_by_the_next_job(tmp_path: Path) -> None:
    root = engagement_root(tmp_path)
    with connect(audit_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO jobs (company, action, arguments, state, queued_at, started_at) "
            "VALUES ('acme', 'fine', '{}', 'running', ?, ?)",
            [utcnow(), utcnow()],
        )

    Jobs(root, {"fine": fine}).submit("acme", "fine", {})

    jobs = wait_for(root, lambda js: js[0]["state"] == "done")
    assert [(j["state"], j["lines"]) for j in reversed(jobs)] == [
        ("failed", [LEFT_RUNNING]),
        ("done", ["ok"]),
    ]


def test_the_queue_goes_on_when_recording_a_failure_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = engagement_root(tmp_path)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    original = Jobs._update

    def update(self: Jobs, job_id: int, **fields: Any) -> None:
        if fields.get("state") == "failed":
            raise OSError("the audit database is locked")
        original(self, job_id, **fields)

    monkeypatch.setattr(Jobs, "_update", update)

    def boom(root: Path, company: str, *, progress: Progress) -> ActionResult:
        raise RuntimeError("a defect")

    jobs = Jobs(root, {"boom": boom, "fine": fine})
    jobs.submit("acme", "boom", {})
    jobs.submit("acme", "fine", {})

    finished = wait_for(root, lambda js: len(js) == 2 and js[0]["state"] == "done")
    assert [(j["action"], j["state"]) for j in reversed(finished)] == [
        ("boom", "failed"),
        ("fine", "done"),
    ]

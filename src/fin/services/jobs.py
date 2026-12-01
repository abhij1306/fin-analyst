"""Background jobs (docs/product.md, SPEC-02): a long action runs in one worker thread while the web
UI shows its progress, so the page answers at once and a reload finds the job again.

Each job is a row of `jobs` in audit.duckdb: queued, running, then done, partial (it did its work
but recorded failures: some files loaded, some not), refused or failed, with
its last progress line, its result lines and the run_id of the run the action recorded. One worker
runs the jobs one at a time, in order; a later job waits as queued. Jobs left queued or running by a
server that stopped are marked interrupted when the next one starts (`recover`).

A job opens its databases `patient`ly (fin.db.conn): a page that reads the same file while the job
wants to write delays the job, never fails it (UI-14). When the file stays in use past that budget
the job is refused with E501 and a line saying what was kept and that it can be run again."""

import json
import queue
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fin.audit.errors import DatabaseLocked, UiActionInvalid, UnexpectedError
from fin.db.conn import JOB_RETRY, connect, patient, utcnow
from fin.db.rows import fetch_dicts, fetch_one
from fin.paths import audit_db_path
from fin.services.result import ActionResult
from fin.wording import on_screen

Work = Callable[..., ActionResult]
ACTIVE = ("queued", "running")
SHOWN = 10
LEFT_RUNNING = "failed: its worker stopped before it could record the outcome"
STILL_LOCKED = (
    "The database stayed in use for about two minutes, so the job stopped. What it saved before "
    "is kept and the step it was on changed nothing: run the job again."
)


class Jobs:
    """The job queue of one data folder. `work` names the actions that may run as jobs."""

    def __init__(self, root: Path, work: dict[str, Work]) -> None:
        self.root = root
        self.work = work
        self._queue: queue.Queue[int] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def recover(self) -> int:
        """Mark the jobs a stopped server left queued or running as interrupted; returns how many.
        Nothing to do before `fin init` made the audit database."""
        path = audit_db_path(self.root)
        if not path.is_file():
            return 0
        with connect(path, write=True) as con:
            rows = con.execute(
                "UPDATE jobs SET state = 'interrupted', ended_at = ? "
                "WHERE state IN ('queued', 'running') RETURNING job_id",
                [utcnow()],
            ).fetchall()
        return len(rows)

    def submit(self, company: str, action: str, arguments: dict[str, Any]) -> int:
        """Queue a job and return its id. E008 for an action that is not a job."""
        if action not in self.work:
            raise UiActionInvalid(f"unknown job {action!r}")
        with connect(audit_db_path(self.root), write=True) as con:
            (job_id,) = fetch_one(
                con,
                "INSERT INTO jobs (company, action, arguments, state, queued_at) "
                "VALUES (?, ?, ?, 'queued', ?) RETURNING job_id",
                [company, action, json.dumps(arguments), utcnow()],
            )
        self._queue.put(job_id)
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._start_worker()
        return int(job_id)

    def _start_worker(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="fin-jobs", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        with patient(JOB_RETRY):
            while True:
                self._next(self._queue.get())

    def _next(self, job_id: int) -> None:
        try:
            self._run(job_id)
        except BaseException as exc:
            lines = [f"unexpected {type(exc).__name__}: {exc}"]
            try:
                self._update(
                    job_id, state="failed", code=UnexpectedError.code,
                    lines=json.dumps(lines), ended_at=utcnow(),
                )  # fmt: skip
            finally:
                with self._lock:
                    self._start_worker()
            raise

    def _update(self, job_id: int, **fields: Any) -> None:
        sets = ", ".join(f"{name} = ?" for name in fields)
        with connect(audit_db_path(self.root), write=True) as con:
            con.execute(f"UPDATE jobs SET {sets} WHERE job_id = ?", [*fields.values(), job_id])

    def _run(self, job_id: int) -> None:
        with connect(audit_db_path(self.root)) as con:
            [job] = fetch_dicts(con, "SELECT * FROM jobs WHERE job_id = ?", [job_id])
        with connect(audit_db_path(self.root), write=True) as con:
            con.execute(
                "UPDATE jobs SET state = 'failed', code = ?, lines = ?, ended_at = ? "
                "WHERE state = 'running' AND job_id <> ?",
                [UnexpectedError.code, json.dumps([LEFT_RUNNING]), utcnow(), job_id],
            )
            con.execute(
                "UPDATE jobs SET state = 'running', started_at = ?, progress = 'started' "
                "WHERE job_id = ?",
                [utcnow(), job_id],
            )

        def progress(line: str) -> None:
            self._update(job_id, progress=line)

        work = self.work[job["action"]]
        arguments = json.loads(job["arguments"])
        result = work(self.root, job["company"], progress=progress, **arguments)
        lines = [on_screen(line) for line in result.lines]
        if result.code == DatabaseLocked.code:
            lines.append(STILL_LOCKED)
        self._update(
            job_id,
            state=_ended(result),
            code=result.code,
            lines=json.dumps(lines),
            run_id=result.run_id,
            ended_at=utcnow(),
        )


def _ended(result: ActionResult) -> str:
    """done; partial when the run did its work but recorded failures; failed for a defect inside the
    action (E012, logged by its run); refused for any other refusal."""
    if result.ok:
        return "done"
    if result.partial:
        return "partial"
    return "failed" if result.code == UnexpectedError.code else "refused"


def list_jobs(root: Path, company: str) -> list[dict[str, Any]]:
    """The company's latest jobs, newest first, with their result lines."""
    path = audit_db_path(root)
    if not path.is_file():
        return []
    with connect(path) as con:
        rows = fetch_dicts(
            con,
            "SELECT job_id, action, state, progress, lines, code, run_id, queued_at, started_at, "
            "ended_at FROM jobs WHERE company = ? ORDER BY job_id DESC LIMIT ?",
            [company, SHOWN],
        )
    return [{**row, "lines": json.loads(row["lines"] or "[]")} for row in rows]

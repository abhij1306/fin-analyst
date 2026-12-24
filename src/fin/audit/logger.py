"""Audit logger (docs/product.md §8). Every `fin` command runs through `execute`.

A run gets a `run_id` and appends records:
- `runs`: a 'start' row when it begins and an 'end' row when it finishes (status, exit code, summary
  counts);
- `events`: structured events (stage, file, level, error code, message, context);
- any other audit table a command records into.

Each record is written at once to `logs/<date>/<run_id>.jsonl`, and appended to
`shared/audit.duckdb` in one transaction when the run ends (`Run.flush` writes earlier). The audit
database is append-only: this module only INSERTs.

Before `fin init` has created the data folder and the audit database, records wait in memory and are
written as soon as their destination exists. A run that still cannot be recorded says so on stderr.
Commands that need the audit database (`audit_required=True`, the default) stop with E001 when it
is missing.
"""

import json
import os
import platform
import shutil
import subprocess
import traceback
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import typer

from fin import __version__
from fin.audit.errors import (
    EXIT_BLOCKED,
    EXIT_COMMAND_ERROR,
    EXIT_FAILURES,
    EXIT_OK,
    DataFolderNotWritable,
    DependencyMissing,
    FinError,
    UnexpectedError,
    not_written,
)
from fin.backup import tidy
from fin.db.conn import connect
from fin.db.rows import insert_rows
from fin.db.schema import current_views
from fin.paths import audit_db_path, data_dir

STATUS_BY_EXIT = {
    EXIT_OK: "ok",
    EXIT_FAILURES: "failures",
    EXIT_COMMAND_ERROR: "error",
    EXIT_BLOCKED: "blocked",
}

_REPO = Path(__file__).resolve().parents[3]
UNHELD = ("runs", "events")
_git_commit_cache: list[str | None] = []


def git_commit() -> str | None:
    """HEAD of the repo fin runs from, or None when it is not a git checkout."""
    if not _git_commit_cache:
        git = shutil.which("git")
        commit = None
        if git is not None and (_REPO / ".git").exists():
            result = subprocess.run(
                [git, "-C", str(_REPO), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            if result.returncode == 0:
                commit = result.stdout.strip()
        _git_commit_cache.append(commit)
    return _git_commit_cache[0]


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _json_default(value: object) -> str:
    if isinstance(value, datetime | date | Path | Decimal):
        return str(value)
    raise TypeError(f"cannot write {type(value).__name__} to the audit log")


class Run:
    """One `fin` command invocation."""

    def __init__(self, command: str, args: dict[str, Any], root: Path) -> None:
        self.started_at = _utcnow()
        self.run_id = f"{self.started_at:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
        self.command = command
        self.args = args
        self.root = root
        self.exit_code = EXIT_OK
        self.loaded = 0
        self.skipped = 0
        self.failed = 0
        self.failure_codes: list[str] = []
        self.pending_review = 0
        self.held = 0
        self.as_json = json_mode(args)
        self._seq = 0
        self._records: list[tuple[str, dict[str, Any]]] = []
        self._jsonl_done = 0
        self._db_done = 0
        self._db_problem: FinError | None = None
        self._jsonl_problem: FinError | None = None
        self._held: list[tuple[str, dict[str, Any]]] | None = None

    @property
    def jsonl_path(self) -> Path:
        return self.root / "logs" / f"{self.started_at:%Y-%m-%d}" / f"{self.run_id}.jsonl"

    def record(self, table: str, row: dict[str, Any]) -> None:
        """Append a row to an audit table (and the JSONL file). `run_id` and `recorded_at` are added
        unless present."""
        full = {"run_id": self.run_id, **row}
        if table != "runs":
            full.setdefault("recorded_at", _utcnow())
        if self._held is not None and table not in UNHELD:
            self._held.append((table, full))
            return
        self._records.append((table, full))
        self._write_jsonl()

    @contextmanager
    def holding(self, *, keep: bool = True) -> Iterator[None]:
        """Hold the audit rows recorded in the block (not runs and events) until it ends: they
        are appended when it ends without an exception and `keep`, else dropped. Wraps a company
        transaction, so what a rolled-back load or a dry run recorded never reaches the audit log.
        A block inside another held block is decided by the outer one."""
        if self._held is not None:
            yield
            return
        self._held = []
        try:
            yield
        except BaseException:
            self._held = None
            raise
        rows, self._held = self._held, None
        if keep:
            self._records.extend(rows)
            self._write_jsonl()

    def event(
        self,
        stage: str,
        message: str,
        *,
        level: str = "info",
        code: str | None = None,
        file: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        self._seq += 1
        self.record(
            "events",
            {
                "seq": self._seq,
                "stage": stage,
                "file": file,
                "level": level,
                "error_code": code,
                "message": message,
                "context": None if context is None else json.dumps(context, default=_json_default),
            },
        )

    def log_error(
        self,
        stage: str,
        message: str,
        code: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Record an error event. A failure to write the JSONL log here is not raised again:
        `finish` reports it and raises the exit code."""
        with suppress(DataFolderNotWritable):
            self.event(stage, message, level="error", code=code, context=context)

    def log_unexpected(self, stage: str, exc: BaseException) -> None:
        """Record an exception that has no error class, with its traceback and the platform. A
        defect (`is_defect`) gets E012; an interrupt or exit has no code."""
        self.log_error(
            stage,
            f"unexpected {type(exc).__name__}: {exc}",
            UnexpectedError.code if is_defect(exc) else None,
            {"traceback": traceback.format_exception(exc), "platform": platform.platform()},
        )

    def unexpected_message(self, exc: BaseException) -> str:
        """What the user is shown for a defect (E012) instead of a traceback: the run_id and the
        log that holds the traceback."""
        log = self.jsonl_path.relative_to(self.root).as_posix()
        return (
            f"unexpected {type(exc).__name__}: {exc}. This is a defect in fin: report "
            f"{UnexpectedError.code} and run_id {self.run_id}; the traceback is in {log}"
        )

    def _run_row(self, record: str, exit_code: int | None) -> dict[str, Any]:
        end = record == "end"
        return {
            "record": record,
            "command": self.command,
            "args": json.dumps(self.args, default=_json_default),
            "started_at": self.started_at,
            "ended_at": _utcnow() if end else None,
            "status": STATUS_BY_EXIT[exit_code] if end and exit_code is not None else "started",
            "exit_code": exit_code if end else None,
            "loaded": self.loaded if end else None,
            "skipped": self.skipped if end else None,
            "failed": self.failed if end else None,
            "pending_review": self.pending_review if end else None,
            "git_commit": git_commit(),
            "fin_version": __version__,
            "duckdb_version": duckdb.__version__,
            "python_version": platform.python_version(),
        }

    def _write_jsonl(self) -> None:
        """Append the pending records to the JSONL file. A failure raises E003 once and is not
        retried (the records stay pending): logging that error must not fail the same way again."""
        if self._jsonl_problem is not None or not (self.root / "logs").is_dir():
            return
        pending = self._records[self._jsonl_done :]
        try:
            self.jsonl_path.parent.mkdir(exist_ok=True)
            with self.jsonl_path.open("a", encoding="utf-8") as handle:
                for table, row in pending:
                    line = {"table": table, **row}
                    handle.write(json.dumps(line, default=_json_default) + "\n")
        except OSError as exc:
            self._jsonl_problem = not_written(f"cannot write {self.jsonl_path}", exc)
            raise self._jsonl_problem from exc
        self._jsonl_done = len(self._records)

    def flush(self, *, required: bool = False) -> None:
        """Append every record not yet in the audit database. If the database is missing, keep the
        records for later; raise E001 instead when `required`."""
        if self._ready(required=required):
            with connect(audit_db_path(self.root), write=True) as con:
                self._insert(con)

    def _ready(self, *, required: bool) -> bool:
        """Whether the audit database can take the records: it exists (its views are brought up to
        date first). Otherwise the reason is kept for `finish` to print, and raised (E001) when
        `required`."""
        path = audit_db_path(self.root)
        if path.is_file():
            current_views(path, "audit")
            self._db_problem = None
            return True
        self._db_problem = DependencyMissing(
            f"audit database {path} does not exist; run `uv run fin init`"
        )
        if required:
            raise self._db_problem
        return False

    def _insert(self, con: duckdb.DuckDBPyConnection) -> None:
        pending = self._records[self._db_done :]
        if not pending:
            return
        alike: dict[tuple[str, str], list[list[Any]]] = {}
        for table, row in pending:
            alike.setdefault((table, ", ".join(row)), []).append(list(row.values()))
        con.execute("BEGIN TRANSACTION")
        for (table, columns), rows in alike.items():
            insert_rows(con, table, rows, columns)
        con.execute("COMMIT")
        self._db_done = len(self._records)

    def start(self, *, required: bool) -> None:
        """Append the start row, written to the JSONL file at once and to the audit database with
        the rest of the run when it finishes (`finish`); with `required`, stop first with E001
        when the audit database cannot take it."""
        self.record("runs", self._run_row("start", None))
        self._ready(required=required)

    def _write_out(self, exit_code: int, *writes: Callable[[], None]) -> int:
        """Write every pending record with `writes` (the JSONL file, the audit database). A failure
        is printed and raises the exit code, which is returned."""
        for write in writes:
            try:
                write()
            except FinError as exc:
                typer.echo(f"{exc} (while writing the audit log)", err=True)
                exit_code = max(exit_code, exc.exit_code)
        if self._jsonl_problem is not None:
            exit_code = max(exit_code, self._jsonl_problem.exit_code)
        return exit_code

    def finish(self, exit_code: int) -> int:
        """Tidy the run's backups (`fin.backup.tidy`) and write the JSONL file out, then append the
        end row with the exit code that results and write every record to the JSONL file and the
        audit database (one transaction), and print the summary when the run loaded, skipped or held
        anything, and the run_id when it did not end well. Returns the final exit code. When
        writing the end row fails, the code rises after the row was made: both codes are printed."""
        try:
            tidy(self.root, self.run_id)
        except OSError as exc:
            self.log_error("backups", f"the backups could not be tidied: {exc}")
        exit_code = self._write_out(exit_code, self._write_jsonl)
        self._records.append(("runs", {"run_id": self.run_id, **self._run_row("end", exit_code)}))
        recorded = exit_code
        exit_code = self._write_out(exit_code, self._write_jsonl, self.flush)
        if exit_code != recorded:
            typer.echo(
                f"run {self.run_id} exits {exit_code}, but its end row records exit {recorded} "
                "where it was written: writing the end row failed",
                err=True,
            )
        if self._db_problem is not None:
            typer.echo(
                f"run {self.run_id} not recorded in the audit database: {self._db_problem}",
                err=True,
            )
        if self._jsonl_done < len(self._records):
            why = self._jsonl_problem or "no logs folder"
            typer.echo(f"run {self.run_id} not written to logs/: {why}", err=True)
        codes = Counter(self.failure_codes)
        by_code = ", ".join(f"{code} x{n}" if n > 1 else code for code, n in sorted(codes.items()))
        failed = f"{self.failed} ({by_code})" if by_code else str(self.failed)
        if not self.as_json:
            counts = (self.loaded, self.skipped, self.failed, self.pending_review, self.held)
            summary = (
                f"summary: loaded {self.loaded}, skipped {self.skipped}, failed {failed}, "
                f"pending review {self.pending_review}, held {self.held}"
            )
            said = [summary] if any(counts) else []
            said += [f"run_id {self.run_id}"] if exit_code != EXIT_OK else []
            if said:
                typer.echo(", ".join(said), err=True)
        return exit_code

    def values(self) -> dict[str, Any]:
        """What a next step's placeholders are filled from: the command's arguments and the run."""
        given = {k: v for k, v in self.args.items() if isinstance(v, str | Path | int)}
        return {**given, "run_id": self.run_id}

    def failure(
        self, code: str, message: str, context: dict[str, Any] | None, next_step: str | None
    ) -> None:
        """Print a failure for the agent: `code: message` and `next: <step>` on stderr (`finish`
        prints the run_id); in JSON mode one object with the run_id on stdout."""
        report_failure(code, message, context, self.run_id, next_step, as_json=self.as_json)


def json_mode(args: dict[str, Any]) -> bool:
    """Whether a command prints JSON: its `--json`, or FIN_OUTPUT=json for every command."""
    from fin.output.as_json import requested

    chosen = args.get("json") is True or requested()
    return chosen or os.environ.get("FIN_OUTPUT", "").lower() == "json"


def report_failure(
    code: str | None,
    message: str,
    context: dict[str, Any] | None,
    run_id: str,
    next_step: str | None,
    *,
    as_json: bool,
) -> None:
    """The failure lines (or the JSON object) of `Run.failure`."""
    if as_json:
        data = {"error": code, "message": message, "context": context or {}}
        typer.echo(json.dumps(data | {"run_id": run_id, "next": next_step}, default=str))
        return
    typer.echo(f"{code}: {message}" if code else message, err=True)
    if next_step:
        typer.echo(f"next: {next_step}", err=True)


def is_defect(exc: BaseException) -> bool:
    """An exception with no error class that is a defect in fin: not an interrupt, and not the
    exit, abort or usage error of the command line."""
    return isinstance(exc, Exception) and not isinstance(
        exc, typer.Exit | typer.Abort | typer.exceptions.TyperException
    )


def execute(
    command: str,
    args: dict[str, Any],
    body: Callable[[Run], None],
    *,
    audit_required: bool = True,
) -> None:
    """Run a command body inside an audited run, then exit with the run's exit code.

    A raised FinError is logged as an error event with its code and context, printed with the
    run_id and its next step (`Run.failure`; one JSON object in JSON mode), and becomes the exit
    code. The body sets `run.exit_code` (for example EXIT_FAILURES) and the summary counters. A
    defect (`is_defect`) is logged (E012, with its traceback) and shown as E012 with the run_id,
    exiting 2; an interrupt is logged and re-raised.
    """
    run = Run(command, args, data_dir())
    exit_code = EXIT_OK
    try:
        run.start(required=audit_required)
        body(run)
        exit_code = run.exit_code
    except FinError as exc:
        run.log_error(command, exc.message, exc.code, exc.context)
        run.failure(exc.code, exc.message, exc.context, exc.what_to_do(**run.values()))
        exit_code = exc.exit_code
    except BaseException as exc:
        run.log_unexpected(command, exc)
        if not is_defect(exc):
            run.finish(EXIT_COMMAND_ERROR)
            raise
        defect = UnexpectedError(run.unexpected_message(exc))
        run.failure(defect.code, defect.message, None, defect.what_to_do(**run.values()))
        exit_code = EXIT_COMMAND_ERROR
    exit_code = run.finish(exit_code)
    if exit_code != EXIT_OK:
        raise typer.Exit(exit_code)

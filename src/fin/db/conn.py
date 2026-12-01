"""The only way to open a DuckDB file (CLAUDE.md).

Connections are short-lived (a `with` block) and read-only unless the caller asks for `write=True`.
Opening a file another process holds is retried with exponential backoff; after the last attempt it
raises E501. A page reads with the short default budget; a background job of `fin ui` opens inside
`patient()`, so its write waits for the pages reading the same file far longer than a page waits
(UI-14). `transaction` wraps a unit of writes: COMMIT, or ROLLBACK on any exception.
Inside `held_reads` a file opened for reading stays open until the block ends, so a request of
`fin ui` opens each database once, not once per query.
`data_version` is the change marker of a database file: it changes with every write through fin.
`remembered` keeps a result computed on a read-only connection until that marker changes.
A connection to a company database of a data folder that no other connection of this process
holds brings its `rule_values` up to the playbook first (`fin.playbook.values.stale`), so every
reader, `fin sql` included, computes with the rules in force.
"""

import copy
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from fin.audit.errors import (
    DatabaseLocked,
    DataFolderNotWritable,
    DependencyMissing,
    ReadOnlyViolation,
)

# ext: DuckDB reports a file another process holds as "Could not set lock ... Conflicting lock is
# held" (macOS, Linux) or "being used by another process" (Windows); in one process, an open in the
# other mode or during another thread's attach or close gives the last two markers.
_LOCKED = (duckdb.IOException, duckdb.ConnectionException, duckdb.ResourceInUseException)
_LOCK_MARKERS = (
    "could not set lock",
    "conflicting lock",
    "being used by another process",
    "different configuration than existing connections",
    "unique file handle conflict",
)


@dataclass(frozen=True)
class LockRetry:
    """How to retry a locked file: `attempts` tries in total, sleeping `base_delay` seconds after
    the first failure and doubling each time, at most `max_delay`. Five tries is docs/product.md
    §9; tests shorten `base_delay`."""

    attempts: int = 5
    base_delay: float = 0.2
    max_delay: float = 2.0

    def delay(self, attempt: int) -> float:
        return min(self.base_delay * 2 ** (attempt - 1), self.max_delay)


THREADS = 2
"""DuckDB threads per database. A company database is small: DuckDB's per-thread setup of a
parallel aggregate costs more than the work, and a view with many aggregates took several times
longer on every core of the machine than on two."""

DEFAULT_RETRY = LockRetry()
JOB_RETRY = LockRetry(attempts=64)
_retry: ContextVar[LockRetry | None] = ContextVar("fin_lock_retry", default=None)
_held: ContextVar["_Held | None"] = ContextVar("fin_held_reads", default=None)
_writes: Counter[str] = Counter()
_writes_lock = threading.Lock()
_open_now: Counter[str] = Counter()
OPENS: Counter[str] = Counter()
"""How many times `connect` opened each database file (by resolved path) that no other connection
of this process held: an open that reads the whole catalogue (tests count them)."""


@contextmanager
def patient(retry: LockRetry = JOB_RETRY) -> Iterator[None]:
    """Every `connect` in the block that names no retry of its own uses `retry` (a job: about two
    minutes of waiting for the readers of the file before E501)."""
    token = _retry.set(retry)
    try:
        yield
    finally:
        _retry.reset(token)


@contextmanager
def held_reads() -> Iterator[None]:
    """Inside the block, the first read-only open of a database file keeps one more read-only
    connection to it open until the block ends, so every later open of that file in the block
    reuses the open database (a fresh open of a company database reads its whole catalogue, about
    a quarter of a second; a reuse about a millisecond). A write open of a held file closes the
    held connection first, and the next read holds it again. `fin ui` reads each request inside
    one (`fin.ui.server`)."""
    held = _Held()
    token = _held.set(held)
    try:
        yield
    finally:
        _held.reset(token)
        held.ended = True
        for key in list(held.cons):
            _release(held, key)


@dataclass
class _Held:
    """The connections `held_reads` keeps open; none is added once its block has ended (a
    response streamed after it keeps the context)."""

    cons: dict[str, duckdb.DuckDBPyConnection] = field(default_factory=dict)
    ended: bool = False


def _hold(key: str, path: Path, retry: LockRetry, write: bool) -> None:
    held = _held.get()
    if write or path.name == ":memory:" or held is None or held.ended or key in held.cons:
        return
    held.cons[key] = _open(path, False, retry)
    with _writes_lock:
        _open_now[key] += 1


def _drop_held(key: str) -> None:
    """Close the held connection to `key` before a write opens it."""
    held = _held.get()
    if held is not None:
        _release(held, key)


def _release(held: _Held, key: str) -> None:
    con = held.cons.pop(key, None)
    if con is None:
        return
    con.close()
    with _writes_lock:
        _open_now[key] -= 1


def file_marker(path: Path) -> tuple[object, ...]:
    """The size and modification time of a database file and of its WAL file (None for one that
    is not there): what a write by any process changes."""
    marks: list[object] = []
    for part in (path, path.with_name(path.name + ".wal")):
        try:
            stat = part.stat()
        except FileNotFoundError:
            marks.append(None)
            continue
        marks.append((stat.st_size, stat.st_mtime_ns))
    return tuple(marks)


_own: dict[str, tuple[object, object]] = {}


def own_write(path: Path) -> tuple[object, object] | None:
    """(the `file_marker` of `path` when this process last opened it for writing, the marker
    when that connection closed), or None: a file whose marker now is the second was last
    changed by that write of this process (no other process could write while it held the
    file)."""
    return _own.get(str(path.resolve()))


def data_version(path: Path) -> tuple[object, ...]:
    """The change marker of a database file: `file_marker` with the writes this process made
    through `connect`. Equal markers mean no write through fin in between."""
    return (_writes[str(path.resolve())], *file_marker(path))


_read_paths: dict[int, Path] = {}
_read_versions: dict[int, tuple[object, ...]] = {}
_read_temps: dict[int, set[str]] = {}
_results: dict[str, tuple[tuple[object, ...], dict[object, object]]] = {}


def remembered[T](con: duckdb.DuckDBPyConnection, key: object, compute: Callable[[], T]) -> T:
    """`compute()` once per state of the database file that `con` reads: a later call with the
    same `key` while `data_version` of the file is unchanged returns the same result, and the
    first call after any write recomputes it. Only for a read-only connection of `connect` (no other
    connection can write the file while it is open); on any other connection, a write one included
    (it may hold changes not committed yet), it computes every time. `key` must name everything
    the result depends on outside the database file. Each caller gets its own copy, so one that
    changes the result changes nothing another caller sees. The marker is read once per
    connection: it cannot change while the connection is open."""
    path = _read_paths.get(id(con))
    if path is None:
        return compute()
    version = _read_versions.get(id(con))
    if version is None:
        version = _read_versions[id(con)] = data_version(path)
    with _writes_lock:
        held = _results.get(str(path))
        if held is None or held[0] != version:
            held = (version, {})
            _results[str(path)] = held
        if key in held[1]:
            return copy.deepcopy(held[1][key])  # type: ignore[return-value]
    value = compute()
    with _writes_lock:
        held[1][key] = copy.deepcopy(value)
    return value


def reads_file(con: duckdb.DuckDBPyConnection) -> bool:
    """True for a read-only connection of `connect` to a database file: one whose view of the file
    cannot change while it is open (`remembered` keeps results only for these)."""
    return id(con) in _read_paths


def temporary_names(con: duckdb.DuckDBPyConnection) -> set[str]:
    """The names of the TEMP tables a reader made on `con` (`fin.db.stack`): a set that lives as
    long as the read-only connection."""
    return _read_temps.setdefault(id(con), set())


_kept: dict[object, tuple[object, object]] = {}


def remembered_while[T](
    con: duckdb.DuckDBPyConnection,
    key: object,
    marker: Callable[[], object],
    compute: Callable[[], T],
) -> T:
    """`compute()` once per value of `marker()`: a later call with the same `key` and an equal
    marker returns the same result, whatever was written in between, so the marker must change
    whenever anything the result reads changes (`fin.reconcile.inputs` fingerprints the tables a
    reconciliation reads). Like `remembered`, only on a read-only connection of `connect`; on any
    other it computes every time, without the marker. Each caller gets its own copy."""
    if not reads_file(con):
        return compute()
    entry = (str(_read_paths[id(con)]), key)
    mark = marker()
    with _writes_lock:
        held = _kept.get(entry)
        if held is not None and held[0] == mark:
            return copy.deepcopy(held[1])  # type: ignore[return-value]
    value = compute()
    with _writes_lock:
        _kept[entry] = (mark, copy.deepcopy(value))
    return value


def remembered_file[T](path: Path, key: object, compute: Callable[[], T]) -> T:
    """`remembered` for a read of a shared database (dictionary, audit) that opens its own
    read-only connection in `compute`: a later call while `data_version` of `path` is unchanged
    returns the result without opening the file. The result is kept only when the marker is the
    same before and after `compute` (no write in between). A company database always computes:
    opening it is what brings its rule values up to the playbook."""
    if path.parent.name == "companies":
        return compute()
    version = data_version(path)
    with _writes_lock:
        held = _results.get(str(path))
        if held is not None and held[0] == version and key in held[1]:
            return copy.deepcopy(held[1][key])  # type: ignore[return-value]
    value = compute()
    if data_version(path) != version:
        return value
    with _writes_lock:
        held = _results.get(str(path))
        if held is None or held[0] != version:
            held = (version, {})
            _results[str(path)] = held
        held[1][key] = copy.deepcopy(value)
    return value


def no_company_message(company: str) -> str:
    """E001's text for a company with no database (never ingested, or deleted)."""
    return (
        f"no database for company {company}; ingest its documents first "
        f"(`uv run fin ingest {company}`)"
    )


@contextmanager
def connect(
    path: Path, *, write: bool = False, retry: LockRetry | None = None, rules: bool = True
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open `path` for one short unit of work. Read-only unless `write=True`; a write mode open
    creates the file. The retry is `retry`, else the one `patient` set, else DEFAULT_RETRY.
    `rules=False` skips bringing a company database's rule values up to the playbook (the sync
    itself).

    Raises E001 if a read-only open finds no file, E501 if the file stays locked, E502 if a
    statement tries to write through a read-only connection, and E003 if the file cannot be opened
    for any other reason.
    """
    if not write and not path.is_file():
        if path.parent.name == "companies":
            raise DependencyMissing(no_company_message(path.stem))
        raise DependencyMissing(f"database {path} does not exist; run `uv run fin init`")
    key = str(path.resolve())
    if write:
        _drop_held(key)
    with _writes_lock:
        first = not _open_now[key]
        _open_now[key] += 1
        OPENS[key] += 1 if first else 0
    try:
        chosen = retry or _retry.get() or DEFAULT_RETRY
        con = _open_current(path, write, chosen, first and rules)
        before = file_marker(path) if write else None
        try:
            _hold(key, path, chosen, write)
            if not write:
                _read_paths[id(con)] = path
            yield con
        except duckdb.InvalidInputException as exc:
            if not write and "read-only mode" in str(exc):
                raise ReadOnlyViolation(
                    f"write attempted on read-only connection to {path}"
                ) from exc
            raise
        finally:
            _read_paths.pop(id(con), None)
            _read_versions.pop(id(con), None)
            _read_temps.pop(id(con), None)
            con.close()
            if write:
                _own[key] = (before, file_marker(path))
    finally:
        with _writes_lock:
            _open_now[key] -= 1
            if write:
                _writes[key] += 1


def _open_current(
    path: Path, write: bool, retry: LockRetry, first: bool
) -> duckdb.DuckDBPyConnection:
    """Open `path`; when no other connection of this process has it open and it is a company
    database whose `rule_values` differ from the playbook, write them first."""
    con = _open(path, write, retry)
    if not first or path.parent.name != "companies":
        return con
    from fin.playbook.values import stale
    from fin.playbook.values import write as write_values

    wanted = stale(con, path)
    if wanted is None:
        return con
    if not write:
        con.close()
        con = _open(path, True, retry)
    try:
        with transaction(con):
            write_values(con, wanted)
    except BaseException:
        con.close()
        raise
    if write:
        return con
    con.close()
    with _writes_lock:
        _writes[str(path.resolve())] += 1
    return _open(path, False, retry)


def lock_files(con: duckdb.DuckDBPyConnection) -> None:
    """Close the connection to everything outside its database, for good: no read_csv, read_blob,
    glob, COPY or ATTACH of a file, and the setting cannot be changed back. `fin sql` calls it
    before it runs the user's SQL, so a statement cannot read the original files, the logs or the
    exports. Idempotent: the setting holds for every connection to the same database in this
    process until the last one closes, so a second call finds it closed already."""
    row = con.execute(
        "SELECT current_setting('enable_external_access'), current_setting('lock_configuration')"
    ).fetchone()
    if row is not None and not row[0] and row[1]:
        return
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")


@contextmanager
def transaction(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """BEGIN; COMMIT when the block ends; ROLLBACK and re-raise on any exception."""
    con.execute("BEGIN TRANSACTION")
    try:
        yield
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")


@contextmanager
def rolled_back(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """BEGIN; ROLLBACK when the block ends, whatever happens: a dry run that writes nothing."""
    con.execute("BEGIN TRANSACTION")
    try:
        yield
    finally:
        con.execute("ROLLBACK")


def scoped(con: duckdb.DuckDBPyConnection, dry: bool) -> AbstractContextManager[None]:
    """`rolled_back` for a dry run, else `transaction`."""
    return rolled_back(con) if dry else transaction(con)


def utcnow() -> datetime:
    """Now in UTC, without a time zone: how every TIMESTAMP column is written."""
    return datetime.now(UTC).replace(tzinfo=None)


def _is_lock(exc: duckdb.Error) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _LOCK_MARKERS)


def _open(path: Path, write: bool, retry: LockRetry) -> duckdb.DuckDBPyConnection:
    last: duckdb.Error | None = None
    for attempt in range(1, retry.attempts + 1):
        try:
            return duckdb.connect(str(path), read_only=not write, config={"threads": THREADS})
        except _LOCKED as exc:
            if not _is_lock(exc):
                cause = " ".join(str(exc).split())
                raise DataFolderNotWritable(f"cannot open database {path}: {cause}") from exc
            last = exc
        if attempt < retry.attempts:
            time.sleep(retry.delay(attempt))
    raise DatabaseLocked(
        f"{path} is locked by another process or connection; gave up after {retry.attempts} "
        "attempts"
    ) from last

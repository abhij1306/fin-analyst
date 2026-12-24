"""The only way to open a DuckDB file (CLAUDE.md).

Connections are short-lived (a `with` block) and read-only unless the caller asks for `write=True`.
Opening a file another process holds is retried with exponential backoff; after the last attempt it
raises E501. `transaction` wraps a unit of writes: COMMIT, or ROLLBACK on any exception.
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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from fin.audit.errors import (
    DatabaseDamaged,
    DatabaseLocked,
    DataFolderNotWritable,
    DependencyMissing,
    DiskFull,
    FinError,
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
_DAMAGE_MARKERS = ("not a valid duckdb database", "corrupt database", "could not read enough bytes")


def _file_problem(path: Path, exc: duckdb.Error) -> FinError | None:
    """What a DuckDB error says about the file itself: E017 when it is damaged (naming its newest
    backup), E016 when the disk is full, else None."""
    said = str(exc).lower()
    if "no space left" in said:
        return DiskFull(f"the disk is full: {path} could not be written")
    if not any(marker in said for marker in _DAMAGE_MARKERS):
        return None
    from fin.backup import copies

    found = copies(path)
    newest = f"its newest backup is {found[0]}" if found else "it has no backup"
    return DatabaseDamaged(f"{path} is damaged ({' '.join(str(exc).split())}); {newest}")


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
_writes: Counter[str] = Counter()
_writes_lock = threading.Lock()
_open_now: Counter[str] = Counter()
OPENS: Counter[str] = Counter()
"""How many times `connect` opened each database file (by resolved path) that no other connection
of this process held: an open that reads the whole catalogue (tests count them)."""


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
_blocks: dict[int, dict[object, object]] = {}
_read_versions: dict[int, tuple[object, ...]] = {}
_read_temps: dict[int, set[str]] = {}
_results: dict[str, tuple[tuple[object, ...], dict[object, object]]] = {}


def remembered[T](
    con: duckdb.DuckDBPyConnection, key: object, compute: Callable[[], T], *, shared: bool = False
) -> T:
    """`compute()` once per state of the database file that `con` reads: a later call with the
    same `key` while `data_version` of the file is unchanged returns the same result, and the
    first call after any write recomputes it. Only for a read-only connection of `connect` (no other
    connection can write the file while it is open); on any other connection, a write one included
    (it may hold changes not committed yet), it computes every time, except inside `unchanged`.
    `key` must name everything
    the result depends on outside the database file. Each caller gets its own copy, so one that
    changes the result changes nothing another caller sees; `shared`: every caller gets the same
    object and only reads it (copying the rows of a register takes longer than reading them). The
    marker is read once per connection: it cannot change while the connection is open."""
    held = _held(con)
    if held is None:
        return compute()
    with _writes_lock:
        if key in held:
            found = held[key]
            return found if shared else copy.deepcopy(found)  # type: ignore[return-value]
    value = compute()
    with _writes_lock:
        held[key] = value if shared else copy.deepcopy(value)
    return value


def recalled(con: duckdb.DuckDBPyConnection, key: object) -> object | None:
    """A copy of what `remembered` keeps for `key` in the current state of the file `con` reads,
    or None when it keeps nothing (nothing computed yet, or `con` is not a read-only connection of
    `connect`)."""
    held = _held(con)
    if held is None:
        return None
    with _writes_lock:
        return copy.deepcopy(held[key]) if key in held else None


def _held(con: duckdb.DuckDBPyConnection) -> dict[object, object] | None:
    path = _read_paths.get(id(con))
    if path is None:
        return _blocks.get(id(con))
    version = _read_versions.get(id(con))
    if version is None:
        version = _read_versions[id(con)] = data_version(path)
    with _writes_lock:
        held = _results.get(str(path))
        if held is None or held[0] != version:
            held = (version, {})
            _results[str(path)] = held
        return held[1]


@contextmanager
def unchanged(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """A block of reads with no write through `con`: on any connection but a read-only one of
    `connect` (which keeps results per state of its file already), `remembered`
    keeps its results until the block ends."""
    if reads_file(con) or id(con) in _blocks:
        yield
        return
    _blocks[id(con)] = {}
    try:
        yield
    finally:
        _blocks.pop(id(con), None)


def reads_file(con: duckdb.DuckDBPyConnection) -> bool:
    """True for a read-only connection of `connect` to a database file: one whose view of the file
    cannot change while it is open (`remembered` keeps results only for these)."""
    return id(con) in _read_paths


def temporary_names(con: duckdb.DuckDBPyConnection) -> set[str]:
    """The names of the TEMP tables a reader made on `con` (`fin.db.stack`): a set that lives as
    long as the read-only connection."""
    return _read_temps.setdefault(id(con), set())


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


def _no_file(path: Path) -> DependencyMissing:
    """E001 for a read of a database that is not there."""
    if path.parent.name == "companies":
        return DependencyMissing(no_company_message(path.stem))
    return DependencyMissing(f"database {path} does not exist; run `uv run fin init`")


@contextmanager
def _named_failures(path: Path, write: bool) -> Iterator[None]:
    """DuckDB's errors of the block as fin's, where fin has one for them (`connect`)."""
    try:
        yield
    except duckdb.InvalidInputException as exc:
        if not write and "read-only mode" in str(exc):
            raise ReadOnlyViolation(f"write attempted on read-only connection to {path}") from exc
        raise
    except duckdb.Error as exc:
        problem = _file_problem(path, exc)
        if problem is None:
            raise
        raise problem from exc


@contextmanager
def connect(
    path: Path, *, write: bool = False, retry: LockRetry | None = None, rules: bool = True
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open `path` for one short unit of work. Read-only unless `write=True`; a write mode open
    creates the file. The retry is `retry`, else DEFAULT_RETRY.
    `rules=False` skips bringing a company database's rule values up to the playbook (the sync
    itself).

    Raises E001 if a read-only open finds no file, E501 if the file stays locked, E502 if a
    statement tries to write through a read-only connection, E016 on a full disk, E017 for a damaged
    file, and E003 if it cannot be opened for any other reason.
    """
    if not write and not path.is_file():
        raise _no_file(path)
    key = str(path.resolve())
    with _writes_lock:
        first = not _open_now[key]
        _open_now[key] += 1
        OPENS[key] += 1 if first else 0
    try:
        chosen = retry or DEFAULT_RETRY
        con = _open_current(path, write, chosen, first and rules)
        before = file_marker(path) if write else None
        try:
            if not write:
                _read_paths[id(con)] = path
            with _named_failures(path, write):
                yield con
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
    database whose `rule_values` differ from the playbook, or whose `fiscal_periods` differ from
    the calendar (`fin.periods.stale`), write them first."""
    con = _open(path, write, retry)
    if not first or path.parent.name != "companies":
        return con
    from fin import periods
    from fin.playbook.values import stale
    from fin.playbook.values import write as write_values

    wanted, calendar = stale(con, path), periods.stale(con, path)
    if wanted is None and calendar is None:
        return con
    if not write:
        con.close()
        con = _open(path, True, retry)
    try:
        with transaction(con):
            if wanted is not None:
                write_values(con, wanted)
            if calendar is not None:
                periods.sync(con, calendar, "config.toml fiscal_year_start_month")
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
        except duckdb.Error as exc:
            problem = _file_problem(path, exc)
            if problem is not None:
                raise problem from exc
            if not isinstance(exc, _LOCKED):
                raise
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

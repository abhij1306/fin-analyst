"""What every diligence loader (`fin.diligence.sources`, `.bank`; registers and payroll through
`sources`) shares: refusing a file already loaded, archiving the original, the `source_files` row,
multi-row inserts, the findings for what was not read (`fin.unread`) and the closing log line. One
place, so the loaders stay alike."""

import hashlib
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DataFolderNotWritable, DuplicateFile
from fin.audit.logger import Run
from fin.db.conn import utcnow
from fin.extract.profiles import Profile
from fin.findings import record
from fin.paths import archive_dir
from fin.unread import CHECK

CHUNK = 500


@dataclass(frozen=True)
class Read:
    """The profile a file was read with (its name and sha256 are recorded) and where the unit of
    its amounts came from."""

    profile: Profile
    unit_from: str


@dataclass(frozen=True)
class Loaded:
    """What a load did; `preview` is set for a load that was rolled back (`fin profile propose`,
    `fin.diligence.preview`)."""

    file_id: int
    period: str | None
    lines: list[str]
    preview: dict[str, Any] | None = None
    profile: str | None = None
    profile_sha256: str | None = None


def clean_text(value: Any) -> str | None:
    """A cell as text with spaces collapsed (a whole-number float as digits); None when blank."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split()) or None


def insert_rows(
    con: duckdb.DuckDBPyConnection, table: str, columns: str, rows: list[list[Any]]
) -> None:
    """Insert rows with multi-row INSERTs of CHUNK rows."""
    for start in range(0, len(rows), CHUNK):
        chunk = rows[start : start + CHUNK]
        marks = ", ".join("(" + ", ".join("?" for _ in chunk[0]) + ")" for _ in chunk)
        con.execute(
            f"INSERT INTO {table} ({columns}) VALUES {marks}", [v for row in chunk for v in row]
        )


def archive_target(run: Run, company: str, path: Path, sha256: str) -> str:
    """Where `archive_copy` puts the file, relative to the data folder; nothing is copied."""
    target = archive_dir(run.root, company) / f"{sha256}{path.suffix.lower()}"
    return target.relative_to(run.root).as_posix()


def archive_copy(run: Run, company: str, path: Path, sha256: str) -> str:
    target = archive_dir(run.root, company) / f"{sha256}{path.suffix.lower()}"
    try:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot copy {path} to {target}: {exc}") from exc
    return target.relative_to(run.root).as_posix()


def archive_reading(run: Run, company: str, reading: Path) -> tuple[str, str]:
    """Copy a reading CSV into the company archive (once) as `<sha256>.reading.csv`; its sha256
    and archive path relative to the data folder."""
    sha256 = hashlib.sha256(reading.read_bytes()).hexdigest()
    target = archive_dir(run.root, company) / f"{sha256}.reading.csv"
    try:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(reading, target)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot copy {reading} to {target}: {exc}") from exc
    return sha256, target.relative_to(run.root).as_posix()


def refuse_duplicate(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], name: str, sha256: str
) -> None:
    """E105 when a file with this sha256 is already a source file of this engagement (even a
    superseded one; the message then says how to make its content current again). Source files
    belong to the engagement they were loaded into, so a new engagement loads the same file again
    (DI-8)."""
    earlier = con.execute(
        "SELECT file_id, status, superseded_by FROM source_files WHERE sha256 = ? "
        "AND engagement_id = ? ORDER BY file_id DESC",
        [sha256, engagement["engagement_id"]],
    ).fetchone()
    if earlier is None:
        return
    message = f"{name}: already loaded as source file_id {earlier[0]} (same sha256)"
    if earlier[1] == "superseded":
        message += (
            f"; it is superseded by file_id {earlier[2]}, and fin loads the same bytes once. To "
            "make this content current again, open it, save it as a new file (its bytes change) "
            "and load that"
        )
    raise DuplicateFile(message)


def add_file(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    source: tuple[str, str, str, str],
    covers: tuple[str, str, date, date, Read],
) -> dict[str, Any]:
    """Insert the `source_files` row of a file being loaded; the row (with its file_id).
    `source`: (kind, file name, sha256, archive path); `covers`: (period, basis, first date, last
    date, the profile it was read with and where its unit came from)."""
    (kind, name, sha256, archive), (period, basis, start, end, read) = source, covers
    file: dict[str, Any] = {
        "engagement_id": engagement["engagement_id"],
        "kind": kind,
        "file_name": name,
        "sha256": sha256,
        "archive_path": archive,
        "period": period,
        "period_start": start,
        "period_end": end,
        "basis": basis,
        "profile": read.profile.name,
        "status": "loaded",
        "run_id": run.run_id,
        "ingested_at": utcnow(),
        "profile_sha256": read.profile.sha256,
        "unit_from": read.unit_from,
    }
    row = con.execute(
        f"INSERT INTO source_files ({', '.join(file)}) VALUES ({', '.join('?' for _ in file)}) "
        "RETURNING file_id",
        list(file.values()),
    ).fetchone()
    assert row is not None
    file["file_id"] = int(row[0])
    return file


def record_unread(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    notes: list[dict[str, Any]],
    file: dict[str, Any],
) -> list[str]:
    """Record what was not read as filed as findings on the file; the line to show."""
    named = {"file_name": file["file_name"], "check_name": CHECK, "statement": file["kind"]}
    rows = [{**n, **named, "period": file["period"]} for n in notes]
    where = f"file_id = ? AND check_name = '{CHECK}'"
    record(run, company, con, rows, where, [file["file_id"]], file["file_id"])
    if not rows:
        return []
    return [
        f"{len(rows)} rows or cells not read as filed (findings, not failures): "
        f"`fin findings list {company}`"
    ]


def log_load(
    run: Run, company: str, file: dict[str, Any], lines: list[str], archive: str
) -> Loaded:
    """Count the load and log it (`lines`: what is shown, the head first); the `Loaded`."""
    run.loaded += 1
    run.event(
        "ingest",
        "; ".join(lines),
        file=f"{company}/{file['file_name']}",
        context={
            "file_id": file["file_id"],
            "kind": file["kind"],
            "period": file["period"],
            "archive": archive,
        },
    )
    return Loaded(
        file["file_id"],
        file["period"],
        lines,
        profile=file["profile"],
        profile_sha256=file["profile_sha256"],
    )

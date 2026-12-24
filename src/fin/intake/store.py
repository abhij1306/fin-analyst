"""What fin remembers of the files it was given (`intake_files`, one row per path;
`intake_folders`): each file's size, time, content hash and kind, so the next run reads only what
is new or changed, and where a content is loaded."""

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb

from fin.audit.logger import Run
from fin.db.conn import transaction
from fin.diligence.bank_mask import mask_name
from fin.diligence.mask import Masker
from fin.extract.profiles import KINDS
from fin.ingest_read import is_document
from fin.intake.kinds import GOOGLE_LINKS, REASONS
from fin.paths import inbox_dir

DATALESS = 0x40000000  # ext: macOS SF_DATALESS, a cloud file whose content is not on this disk
COLUMNS = (
    "location, name, size, mtime_ns, sha256, kind, profile, period, reason, tried, failure, removed"
)
OPEN = "(SELECT max(engagement_id) FROM engagement WHERE status = 'open')"
LOADED = f"""
SELECT sha256, 'doc_id ' || max(doc_id), bool_or(status = 'held') FROM documents GROUP BY sha256
UNION ALL
SELECT sha256, 'source file_id ' || max(file_id), bool_or(status = 'held') FROM source_files
WHERE {OPEN} IS NULL OR engagement_id = {OPEN} GROUP BY sha256
UNION ALL
SELECT sha256, 'reference file #' || max(ref_file_id), false FROM reference_files GROUP BY sha256
UNION ALL
SELECT sha256, 'operating figures (load ' || max(file_id) || ')', false FROM operating_files
GROUP BY sha256
"""


@dataclass(frozen=True)
class File:
    """One file of a folder. `name`: its path in the folder; `reason`: a key of
    `fin.intake.kinds.REASONS` when fin does not load it; `tried`: what could read it when its kind
    was decided; `was`: the content this path had before it changed; `told`: an earlier run said the
    same of it."""

    location: str
    name: str
    size: int
    mtime_ns: int
    sha256: str | None
    kind: str
    profile: str | None
    period: str | None
    reason: str | None
    tried: str
    failure: str | None = None
    removed: bool = False
    was: str | None = None
    told: bool = False

    @property
    def usable(self) -> bool:
        return self.reason is None and self.kind != "archive" and not self.removed

    @property
    def of_engagement(self) -> bool:
        return self.kind in KINDS


@dataclass(frozen=True)
class Loads:
    """Where each content is loaded as its kind (`where`: sha256 -> what holds it), which wait on
    their findings (`held`), whether an engagement is open, and which are stored as plain tables
    (`tables`; a file loaded as its kind takes their place)."""

    where: dict[str, str]
    held: set[str]
    engagement: bool
    tables: frozenset[str] = frozenset()


def loads(con: duckdb.DuckDBPyConnection) -> Loads:
    found = con.execute(LOADED).fetchall()
    row = con.execute(f"SELECT {OPEN}").fetchone()
    held = {sha for sha, _, waits in found if waits}
    tables = frozenset(sha for (sha,) in con.execute("SELECT sha256 FROM table_files").fetchall())
    where = {sha: where for sha, where, _ in found}
    return Loads(where, held, bool(row and row[0] is not None), tables)


def remembered(con: duckdb.DuckDBPyConnection) -> dict[str, File]:
    """The files of earlier runs by location."""
    rows = [File(*r) for r in con.execute(f"SELECT {COLUMNS} FROM intake_files").fetchall()]
    return {f.location: f for f in rows}


def date_told(con: duckdb.DuckDBPyConnection, sha256: str) -> date | None:
    """The date the user gave a file that states none (`--as-on`), kept with its content."""
    row = con.execute("SELECT as_on FROM file_dates WHERE sha256 = ?", [sha256]).fetchone()
    return row[0] if row else None


def keep_date(con: duckdb.DuckDBPyConnection, sha256: str, as_on: date, run_id: str) -> None:
    con.execute("INSERT OR REPLACE INTO file_dates VALUES (?, ?, ?)", [sha256, as_on, run_id])


def without_unit(con: duckdb.DuckDBPyConnection) -> tuple[list[File], list[str]]:
    """The files held as they state no unit, as they were taken in, and the names of those
    loaded on their own with `--kind`, whose place is not kept."""
    held = dict(
        con.execute(
            "SELECT s.sha256, s.file_name FROM source_files s JOIN findings f USING (file_id) "
            "WHERE s.status = 'held' AND f.status = 'open' AND f.finding = 'unit_not_stated'"
        ).fetchall()
    )
    files = [f for f in remembered(con).values() if f.sha256 in held]
    return files, sorted(held[sha] for sha in held.keys() - {f.sha256 for f in files})


def folders(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [f for (f,) in con.execute("SELECT folder FROM intake_folders ORDER BY 1").fetchall()]


def store(
    run: Run, con: duckdb.DuckDBPyConnection, files: Iterable[File], folder: Path | None
) -> None:
    """Remember the files of this run, and the folder they came from. A number in a bank
    statement's name gets its token here, before anything is printed."""
    with transaction(con):
        masker = Masker(con, run.run_id)
        for f in files:
            if f.kind == "bank":
                mask_name(masker, f.name)
            con.execute(
                f"INSERT OR REPLACE INTO intake_files ({COLUMNS}, run_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [f.location, f.name, f.size, f.mtime_ns, f.sha256, f.kind, f.profile, f.period,
                 f.reason, f.tried, f.failure, f.removed, run.run_id],
            )  # fmt: skip
        if folder is not None:
            con.execute(
                "INSERT OR REPLACE INTO intake_folders VALUES (?, ?)", [str(folder), run.run_id]
            )


def outcome(con: duckdb.DuckDBPyConnection, sha256: str | None, failure: str | None) -> None:
    """What the load of a content came to: `failure` as shown, or None when it loaded."""
    con.execute(
        "UPDATE intake_files SET failure = ?, removed = false WHERE sha256 = ?", [failure, sha256]
    )


def forget(con: duckdb.DuckDBPyConnection, sha256: str) -> None:
    """A content the user deleted from fin: a folder never loads it again by itself. It gets a row
    of its own, kept when another file takes its path; its kind is read when a folder has it."""
    con.execute("UPDATE intake_files SET removed = true WHERE sha256 = ?", [sha256])
    con.execute(
        f"INSERT INTO intake_files ({COLUMNS}, run_id) SELECT 'deleted ' || $sha, 'deleted', 0, 0, "
        "$sha, 'unknown', NULL, NULL, 'deleted', '', NULL, true, '' "
        "WHERE NOT EXISTS (SELECT 1 FROM intake_files WHERE location = 'deleted ' || $sha)",
        {"sha": sha256},
    )


@dataclass(frozen=True)
class Left:
    """The files of a company's folders that are loaded as nothing, by name: `waiting`, which
    `fin ingest <co>` would load now (new, changed, or recognised and not loaded), and `unread`,
    which fin cannot load, each with why: how its load failed, or the reason it has no kind
    (`fin.intake.kinds.REASONS`)."""

    waiting: list[str]
    unread: dict[str, str]


def not_loaded(root: Path, company: str, con: duckdb.DuckDBPyConnection | None) -> Left:
    """What is left of the company's folders (its inbox and those given before)."""
    known = remembered(con) if con is not None else {}
    done = loads(con) if con is not None else Loads({}, set(), False)
    held = done.where.keys() | done.tables
    given = [Path(f) for f in folders(con)] if con is not None else []
    out: dict[str, str] = {}
    for folder in {inbox_dir(root, company), *given}:
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            parts = path.relative_to(folder).parts
            if not all(is_document(Path(p)) for p in parts) or path.is_symlink():
                continue
            seen = known.get(str(path))
            if not path.is_file() or (seen is not None and unchanged(seen, path)):
                continue
            if not_here(path) is None and content_hash(path) not in held:
                out[str(path)] = "/".join(parts)
    unread = {}
    for f in known.values():
        path = Path(f.location)
        if f.removed or not path.is_file() or not unchanged(f, path):
            continue
        if f.usable and f.sha256 not in done.where:
            out.setdefault(str(f.sha256), f.name)
        elif f.reason is not None and f.sha256 not in held:
            unread[f.name] = f.failure or REASONS[f.reason][0]
    return Left(sorted(out.values()), dict(sorted(unread.items())))


def unchanged(seen: File, path: Path) -> bool:
    """Whether the file at `path` has the size and time it had when it was read."""
    stat = path.stat()
    return (stat.st_size, stat.st_mtime_ns) == (seen.size, seen.mtime_ns)


def not_here(path: Path) -> str | None:
    """The reason a file's content is not on this disk (`fin.intake.kinds.REASONS`), or None."""
    if path.suffix.lower() in GOOGLE_LINKS:
        return "google_link"
    stat = _stat(path)
    if getattr(stat, "st_flags", 0) & DATALESS:
        return "online_only"
    return None if stat.st_size else "empty"


def _stat(path: Path) -> os.stat_result:
    return path.stat()


def content_hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()

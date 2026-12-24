"""Backups before a change: `backup` copies a file of the data folder (and its WAL file) to
`backups/<run_id>/<its path in the data folder>` before fin changes it, as a copy-on-write clone
where the file system makes one. Every change of a database, a decision store or playbook.toml
calls it first. `tidy` ends every run: a copy of a file the run did not change after all (a
refusal, a dry run, the same result again) is dropped, and old backups go (`prune`)."""

import ctypes
import os
import shutil
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from fin.audit.errors import not_written
from fin.db.conn import file_marker
from fin.paths import backups_dir

if TYPE_CHECKING:
    from fin.audit.logger import Run

_CLONEFILE = ctypes.CDLL(None).clonefile if sys.platform == "darwin" else None
DELETED = "deleted"
"""The empty file in the backup of a deleted company: the only copy of it, so `prune` keeps it."""
KEEP_LATEST = 20 if sys.platform == "darwin" else 5
"""A clone takes no space until the database changes; a full copy takes its whole size, and a
decision a minute filled 2 GB with copies of one 84 MB database."""
KEEP_DAILY = timedelta(days=30)
CHANGED_ONLY = ("companies", "shared", "templates")
"""The folders a change backs up. A backup that holds any other folder is of files that were
removed: the only copy of them, so `prune` never deletes it."""


def backup(root: Path, path: Path, run: "Run") -> Path:
    """Copy `path` to the run's backup folder (`copy_into`)."""
    return copy_into(backups_dir(root) / run.run_id, root, path)


def copy_into(folder: Path, root: Path, path: Path) -> Path:
    """Copy `path` (and its WAL file, if any) to `folder/<path in data folder>`: a copy-on-write
    clone where the file system makes one (`clone`), else a full copy. E003, or E016 on a full
    disk; a copy that failed half-way is removed."""
    target = folder / path.relative_to(root)
    wal = path.with_name(path.name + ".wal")
    copies = [(path, target), (wal, target.with_name(target.name + ".wal"))]
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        for source, copy in copies[: 1 + wal.is_file()]:
            clone(source, copy)
    except OSError as exc:
        for _, copy in copies:
            copy.unlink(missing_ok=True)
        _remove_empty(folder)
        raise not_written(f"cannot back up {path} to {target}", exc) from exc
    return target


def clone(source: str | Path, target: str | Path) -> None:
    """Copy `source` to the new file `target` with its times and mode: on macOS a clonefile
    (APFS shares the blocks until either file changes, so a database of any size is copied at
    once), else, or when the file system cannot clone, `shutil.copy2`. Either is a whole,
    separate file. OSError when neither can."""
    if _CLONEFILE is not None and _CLONEFILE(os.fsencode(source), os.fsencode(target), 0) == 0:
        return
    shutil.copy2(source, target)


def copies(database: Path) -> list[Path]:
    """The backups of a database file of the data folder, newest first: by the second in the run id,
    then by when the copy was made (two runs of one second differ only by a random suffix)."""
    folder = database.parent
    return sorted(
        backups_dir(folder.parent).glob(f"*/{folder.name}/{database.name}"),
        key=lambda copy: (copy.parents[1].name[:16], copy.stat().st_ctime_ns),
        reverse=True,
    )


def tidy(root: Path, run_id: str) -> None:
    """End of a run: drop its copies of files it did not change, then, when it made a backup,
    the old ones."""
    folder = backups_dir(root) / run_id
    if not folder.is_dir():
        return
    for copy in [p for p in folder.rglob("*") if p.is_file() and p.suffix != ".wal"]:
        live = root / copy.relative_to(folder)
        if live.is_file() and file_marker(live) == file_marker(copy):
            copy.unlink()
            copy.with_name(copy.name + ".wal").unlink(missing_ok=True)
    _remove_empty(folder)
    if folder.is_dir():
        prune(root, datetime.now(UTC))


def prune(root: Path, now: datetime) -> list[str]:
    """Delete old backups; the names of those deleted. Kept for each company, and for the shared
    files on their own: the latest KEEP_LATEST, and the last of each day for KEEP_DAILY. A backup
    of removed files (CHANGED_ONLY) always stays."""
    since = f"{now - KEEP_DAILY:%Y%m%d}"
    seen: Counter[str] = Counter()
    days: set[tuple[str, str]] = set()
    deleted = []
    for folder in sorted((p for p in backups_dir(root).iterdir() if p.is_dir()), reverse=True):
        day = folder.name[:8]
        keep = (folder / DELETED).is_file()
        keep |= any(p.is_dir() and p.name not in CHANGED_ONLY for p in folder.iterdir())
        for name in [p.stem for p in folder.glob("companies/*.duckdb")] or [""]:
            keep |= seen[name] < KEEP_LATEST or (day >= since and (name, day) not in days)
            seen[name] += 1
            days.add((name, day))
        if not keep:
            shutil.rmtree(folder)
            deleted.append(folder.name)
    return deleted


def _remove_empty(folder: Path) -> None:
    """Remove the folders in `folder` that hold nothing, and `folder` itself when it is left
    empty."""
    for path in sorted((p for p in folder.rglob("*") if p.is_dir()), reverse=True):
        if not any(path.iterdir()):
            path.rmdir()
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()

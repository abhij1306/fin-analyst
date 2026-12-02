"""Backups before a change: `backup` copies a file of the data folder (and its WAL file) to
`backups/<run_id>/<its path in the data folder>` before fin changes it, as a copy-on-write clone
where the file system makes one. Every change of a database, a decision store or playbook.toml
calls it first."""

import ctypes
import shutil
import sys
from pathlib import Path

from fin.audit.errors import DataFolderNotWritable
from fin.audit.logger import Run
from fin.paths import backups_dir

_CLONEFILE = ctypes.CDLL(None).clonefile if sys.platform == "darwin" else None


def backup(root: Path, path: Path, run: Run) -> Path:
    """Copy `path` (and its WAL file, if any) to `backups/<run_id>/<path in data folder>`: a
    copy-on-write clone where the file system makes one (`clone`), else a full copy."""
    target = backups_dir(root) / run.run_id / path.relative_to(root)
    wal = path.with_name(path.name + ".wal")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        clone(path, target)
        if wal.is_file():
            clone(wal, target.with_name(target.name + ".wal"))
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot back up {path} to {target}: {exc}") from exc
    return target


def clone(source: Path, target: Path) -> None:
    """Copy `source` to the new file `target` with its times and mode: on macOS a clonefile
    (APFS shares the blocks until either file changes, so a database of any size is copied at
    once), else, or when the file system cannot clone, `shutil.copy2`. Either is a whole,
    separate file. OSError when neither can."""
    if _CLONEFILE is not None and _CLONEFILE(bytes(source), bytes(target), 0) == 0:
        return
    shutil.copy2(source, target)

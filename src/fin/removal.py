"""What removing a wrong load shares (one document, one diligence source file, one operating
figures load, one table load): everything is first copied to `backups/<run_id>/` at the same
relative paths, the company database included; the files go after the rows; the audit database
keeps its rows and gets one `deletions` row (`fin.documents`, `fin.diligence.remove`,
`fin.figures.remove`, `fin.plain.remove`)."""

import json
from pathlib import Path

import duckdb

from fin.audit.errors import DataFolderNotWritable
from fin.audit.logger import Run
from fin.backup import backup
from fin.paths import backups_dir, company_db_path, inside

ARCHIVED = (
    "SELECT archive_path FROM documents",
    "SELECT reading_path FROM documents",
    "SELECT archive_path FROM source_files",
    "SELECT archive_path FROM operating_files",
    "SELECT reading_path FROM operating_files",
    "SELECT parse_path FROM bank_statements",
    "SELECT archive_path FROM table_files",
)


def existing(root: Path, paths: set[str | None]) -> list[str]:
    """The `paths` (relative to the data folder) that are files inside it."""
    return sorted(p for p in paths if p and inside(root, root / p).is_file())


def unused(con: duckdb.DuckDBPyConnection, paths: list[str]) -> list[str]:
    """The archived `paths` no row names any more, once the removed rows are gone: a file of the
    same content loaded again (another engagement, or as statements) keeps its copy."""
    kept = {path for query in ARCHIVED for (path,) in con.execute(query).fetchall()}
    return [p for p in paths if p not in kept]


def back_up(run: Run, company: str, files: list[str]) -> Path:
    """Copy the company database and `files` to `backups/<run_id>/`; the backup folder."""
    folder = backups_dir(run.root) / run.run_id
    for path in [company_db_path(run.root, company), *(run.root / file for file in files)]:
        backup(run.root, path, run)
    return folder


def remove_files(
    run: Run, company: str, files: list[str], counts: dict[str, int], backup: Path
) -> None:
    """Remove `files` (the rows are gone already) and append the `deletions` audit row."""
    try:
        for path in files:
            (run.root / path).unlink()
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot remove {path}: {exc}; backup in {backup}") from exc
    finally:
        run.record(
            "deletions",
            {
                "company": company,
                "files_removed": json.dumps(files),
                "row_counts": json.dumps(counts),
                "backup_path": backup.relative_to(run.root).as_posix(),
            },
        )

"""The plain tables of a company (`fin.plain.load`): list them (`fin status`) and
remove one load made by mistake (`fin document delete-table`). Its tables
and rows go in one transaction with its `table_files` and `table_sheets` rows; its archived copy
goes unless another load uses it; a folder does not store the file again by itself
(`fin.intake.store.forget`); everything is backed up first and one `deletions` audit row is
appended (`fin.removal`)."""

from pathlib import Path
from typing import Any

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.db.conn import connect, transaction
from fin.db.rows import fetch_dicts
from fin.intake.store import forget
from fin.paths import company_db_path
from fin.plain.load import SCHEMA, drop
from fin.removal import back_up, existing, remove_files, unused

TABLES = """
SELECT f.file_id, f.file_name, f.loaded_at, f.run_id, t.table_name, t.sheet, t.header_row,
    t.column_count, t.row_count
FROM table_files f JOIN table_sheets t USING (file_id)
ORDER BY f.file_id, t.table_name
"""


def list_tables(root: Path, company: str) -> list[dict[str, Any]]:
    """Every plain table of the company, with the load (file) it came from."""
    db = company_db_path(root, company)
    if not db.is_file():
        return []
    with connect(db) as con:
        return fetch_dicts(con, TABLES)


def format_table(row: dict[str, Any]) -> str:
    """One plain table's line."""
    sheet = f" sheet {row['sheet']!r}" if row["sheet"] is not None else ""
    return (
        f"{SCHEMA}.{row['table_name']}: {row['row_count']} rows, {row['column_count']} columns, "
        f"from {row['file_name']}{sheet} (table load {row['file_id']})"
    )


def delete_table(run: Run, company: str, file_id: int) -> list[str]:
    """Back up, remove and record one table load (`file_id` from `fin status`); the lines to
    show. E001 for a load the company does not have."""
    db = company_db_path(run.root, company)
    if not db.is_file():
        raise DependencyMissing(f"no database for company {company!r}; nothing to delete")
    with connect(db) as con:
        found = fetch_dicts(con, "SELECT * FROM table_files WHERE file_id = ?", [file_id])
    if not found:
        raise DependencyMissing(
            f"{company} has no table load {file_id} (fin status {company}); nothing deleted"
        ).with_context(file_id=file_id)
    (file,) = found
    paths = existing(run.root, {file["archive_path"]})
    backup = back_up(run, company, paths)
    with connect(db, write=True) as con, run.holding(), transaction(con):
        names = drop(con, file_id)
        forget(con, file["sha256"])
        files = unused(con, paths)
    remove_files(run, company, files, {"table_files": 1, "table_sheets": len(names)}, backup)
    run.event("delete", f"{company}/{file['file_name']}: table load {file_id} removed")
    return [
        f"deleted table load {file_id} of {file['file_name']}: "
        + (", ".join(f"{SCHEMA}.{n}" for n in names) or "no tables"),
        f"removed {len(files)} files: {', '.join(files) or 'none'}",
        f"backup in {backup.relative_to(run.root).as_posix()}/",
    ]

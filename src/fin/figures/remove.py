"""`fin figures delete`: remove one operating figures load that should not have been loaded
(the wrong document or the wrong reading). Its figures and its file row go in one transaction, the
`operating_differs` findings are checked again (one that compared with it is resolved), and its
archived document and reading go unless another load uses them; everything is backed up first
and one `deletions` audit row is appended (`fin.removal`). Removing a wrong load fixes fin's
reading; it does not change what the company filed."""

from pathlib import Path

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.db.conn import connect, transaction
from fin.db.rows import fetch_dicts
from fin.figures.load import record_differences
from fin.metrics.export import refresh_analytics
from fin.paths import company_db_path
from fin.removal import back_up, existing, remove_files, unused


def delete_figures(run: Run, company: str, file_id: int) -> list[str]:
    """Back up, remove and record one operating figures load (`file_id` from fin figures list);
    the lines to show. E001 for a load the company does not have."""
    db = company_db_path(run.root, company)
    if not db.is_file():
        raise DependencyMissing(f"no database for company {company!r}; nothing to delete")
    with connect(db) as con:
        found = fetch_dicts(con, "SELECT * FROM operating_files WHERE file_id = ?", [file_id])
    if not found:
        raise DependencyMissing(
            f"{company} has no operating figures load {file_id} (fin figures list); nothing deleted"
        ).with_context(file_id=file_id)
    (file,) = found
    paths = existing(run.root, {file["archive_path"], file["reading_path"]})
    backup = back_up(run, company, paths)
    with connect(db, write=True) as con, run.holding(), transaction(con):
        figures = con.execute(
            "DELETE FROM operating_figures WHERE file_id = ? RETURNING 1", [file_id]
        ).fetchall()
        con.execute("DELETE FROM operating_files WHERE file_id = ?", [file_id])
        differ = record_differences(run, company, con)
        files = unused(con, paths)
    counts = {"operating_figures": len(figures), "operating_files": 1}
    remove_files(run, company, files, counts, backup)
    run.event("delete", f"{company}/{file['file_name']}: operating figures load {file_id} removed")
    refresh_analytics(run, [company])
    return [
        f"deleted the operating figures of {file['file_name']} (load {file_id}): "
        f"{len(figures)} figures",
        f"{differ} operating figures still differ between documents"
        + (f" (`fin findings list {company}`)" if differ else ""),
        f"removed {len(files)} files: {', '.join(files) or 'none'}",
        f"backup in {_relative(run.root, backup)}/",
    ]


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()

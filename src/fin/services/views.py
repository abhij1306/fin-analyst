"""`fin views refresh` (SPEC-23 row 3): bring each company database (and the shared
dictionary) up to the schema files of this fin: missing tables and columns are added and the views
made again, so an update reaches the deals already loaded. Each company database is backed up to
`backups/<run_id>/` first and refreshed in one transaction (`fin.db.schema.refresh_views`)."""

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.backup import backup
from fin.db.conn import no_company_message
from fin.db.schema import ensure_database, refresh_views
from fin.paths import companies_dir, company_db_path, dictionary_db_path


def refresh(run: Run, company: str | None) -> list[str]:
    """Refresh one company's database, or every company's. E508 when a refresh fails (that
    database is unchanged; those before it stay refreshed)."""
    if company is not None:
        paths = [company_db_path(run.root, company)]
        if not paths[0].is_file():
            raise DependencyMissing(no_company_message(company))
    else:
        paths = sorted(companies_dir(run.root).glob("*.duckdb"))
    ensure_database(dictionary_db_path(run.root), "dictionary")
    lines = []
    for path in paths:
        backup(run.root, path, run)
        created = refresh_views(path)
        line = f"views refreshed: {path.stem} ({created} views and macros)"
        run.event("views", line, context={"company": path.stem})
        lines.append(line)
    return lines or ["no company databases to refresh"]

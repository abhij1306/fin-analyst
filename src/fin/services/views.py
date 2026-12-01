"""`fin views refresh` (SPEC-23 row 3): re-create the views of each company database from the
schema files of this fin, so a changed view formula reaches a data folder that already exists. Each
database is backed up to `backups/<run_id>/` first and refreshed in one transaction
(`fin.db.schema.refresh_views`); views hold no data, so this is not a migration."""

from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.db.conn import no_company_message
from fin.db.schema import refresh_views
from fin.paths import companies_dir, company_db_path
from fin.query.write import backup


def refresh(run: Run, company: str | None) -> list[str]:
    """Refresh one company's database, or every company's. E002 when a database's tables differ
    from the schema files, E508 when a refresh fails (that database is unchanged; those before it
    stay refreshed)."""
    if company is not None:
        paths = [company_db_path(run.root, company)]
        if not paths[0].is_file():
            raise DependencyMissing(no_company_message(company))
    else:
        paths = sorted(companies_dir(run.root).glob("*.duckdb"))
    lines = []
    for path in paths:
        backup(run.root, path, run)
        created = refresh_views(path)
        line = f"views refreshed: {path.stem} ({created} views and macros)"
        run.event("views", line, context={"company": path.stem})
        lines.append(line)
    return lines or ["no company databases to refresh"]

"""Deleting one document of a company (`fin document delete`, docs/product.md, SPEC-03).

A document is a file with all its versions (the rows of `documents` with its sha256). Deleting it
removes their rows from every company table with a `doc_id` (raw values, facts, notes, findings,
verify runs and their lines) in one transaction, and resolves the other documents' findings that
compared a figure with it (open or accepted: what they compared with is gone), checks those
documents again against the ones left, and compares the
stock register with the inventories left (`fin.findings.recheck_stock`), and its files:
the archived original, a reading no other document uses, its notes and the inbox copy with the
same content. Everything is first
copied to `backups/<run_id>/` at the same relative paths, the company database included; the
audit database keeps its rows and gets one `deletions` row. A gate whose inputs change reopens on
its own (`fin.diligence.gates`)."""

from pathlib import Path

import duckdb

from fin import period_conflicts
from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.findings import recheck_held, recheck_stock, set_status
from fin.ingest_read import sha256_of
from fin.map.review import write_pending
from fin.paths import company_db_path, inbox_dir, inside
from fin.removal import back_up, remove_files
from fin.validate.not_run import refresh_cross_document

TABLES_WITH_DOC_ID = (
    "SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t "
    "USING (table_name) WHERE c.column_name = 'doc_id' AND t.table_type = 'BASE TABLE' "
    "ORDER BY c.table_name"
)


def _versions(con: duckdb.DuckDBPyConnection, company: str, doc_id: int) -> list[tuple]:
    """(doc_id, file_name, sha256, archive_path, reading_path) of every version of the file;
    E001 when there is no such document."""
    rows = con.execute(
        "SELECT doc_id, file_name, sha256, archive_path, reading_path FROM documents "
        "WHERE sha256 = (SELECT sha256 FROM documents WHERE doc_id = ?) ORDER BY doc_id",
        [doc_id],
    ).fetchall()
    if not rows:
        raise DependencyMissing(f"{company} has no document {doc_id}; nothing deleted")
    return rows


def _files(root: Path, company: str, con: duckdb.DuckDBPyConnection, versions: list[tuple]):
    """The files of the document that exist, relative to the data folder."""
    ids = [v[0] for v in versions]
    marks = ", ".join("?" for _ in ids)
    readings = {v[4] for v in versions if v[4]} - {
        path
        for (path,) in con.execute(
            f"SELECT reading_path FROM documents WHERE doc_id NOT IN ({marks})", ids
        ).fetchall()
    }
    notes = con.execute(f"SELECT markdown_path FROM notes WHERE doc_id IN ({marks})", ids)
    found = {v[3] for v in versions} | readings | {path for (path,) in notes.fetchall()}
    inbox = inbox_dir(root, company)
    for name in {v[1] for v in versions}:
        copy = inbox / name
        inbox_copy = copy.is_file() and copy.resolve().parent == inbox.resolve()
        if inbox_copy and sha256_of(copy) == versions[0][2]:
            found.add(copy.relative_to(root).as_posix())
    return sorted(path for path in found if inside(root, root / path).is_file())


_COMPARED_WITH = """
SELECT f.finding_id FROM findings f
WHERE f.status IN ('open', 'accepted') AND f.check_name IN ('cross_document', 'unit_sanity')
    AND NOT list_contains($ids, f.doc_id)
    AND f.other_sha256 = $sha256
ORDER BY f.finding_id
"""


def _delete_rows(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, ids: list[int], sha256: str
) -> dict[str, int]:
    """Delete the rows of the documents from every table with a doc_id; returns the count per
    table (verify_lines through their verify run). A data-room plan row of the file that says
    loaded is set back to planned and not approved (`dataroom_files`). The years they defined
    follow (`fin.period_conflicts.restate`), and the other documents' cross_document notes
    (`refresh_cross_document`)."""
    marks = ", ".join("?" for _ in ids)
    counts = {}
    con.execute("BEGIN TRANSACTION")
    try:
        compared = con.execute(_COMPARED_WITH, {"ids": ids, "sha256": sha256}).fetchall()
        counts["findings_resolved"] = len(compared)
        set_status(run, company, con, [i for (i,) in compared], "resolved")
        runs = f"SELECT run_id FROM verify_runs WHERE doc_id IN ({marks})"
        counts["verify_lines"] = len(
            con.execute(f"DELETE FROM verify_lines WHERE run_id IN ({runs}) RETURNING 1", ids)
            .fetchall()
        )  # fmt: skip
        years = period_conflicts.removing(con, ids)
        tables = [t for (t,) in con.execute(TABLES_WITH_DOC_ID).fetchall() if t != "documents"]
        for table in [*tables, "documents"]:
            deleted = con.execute(
                f"DELETE FROM {table} WHERE doc_id IN ({marks}) RETURNING 1",
                ids,
            ).fetchall()
            counts[table] = len(deleted)
        counts["dataroom_files"] = len(
            con.execute(
                "UPDATE dataroom_files SET status = 'planned', approved = false, outcome = NULL, "
                "load_run_id = NULL WHERE sha256 = ? AND status = 'loaded' RETURNING 1",
                [sha256],
            ).fetchall()
        )
        period_conflicts.restate(run, con, years)
        refresh_cross_document(con, run.run_id)
        recheck_stock(run, company, con)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return counts


def delete_document(run: Run, company: str, doc_id: int) -> list[str]:
    """Back up, delete and record one document with all its versions; the lines to show."""
    db = company_db_path(run.root, company)
    if not db.is_file():
        raise DependencyMissing(f"no database for company {company!r}; nothing to delete")
    with connect(db) as con:
        versions = _versions(con, company, doc_id)
        files = _files(run.root, company, con, versions)
    backup = back_up(run, company, files)
    ids = [v[0] for v in versions]
    with connect(db, write=True) as con, run.holding():
        compared = [
            doc_id
            for (doc_id,) in con.execute(
                f"SELECT DISTINCT doc_id FROM findings WHERE finding_id IN ({_COMPARED_WITH})",
                {"ids": ids, "sha256": versions[0][2]},
            ).fetchall()
        ]
        counts = _delete_rows(run, company, con, ids, versions[0][2])
    remove_files(run, company, files, counts, backup)
    name = versions[-1][1]
    run.event("delete", f"{company}/{name}: deleted doc_id {ids}", context={"removed": files})
    write_pending(run, company)
    rechecked = recheck_held(run, company, compared)
    return [
        f"deleted {name} (doc_id {', '.join(map(str, ids))}): {counts['facts']} figures, "
        f"{counts['findings']} findings",
        *(
            [f"resolved {n} findings of other documents that compared a figure with it"]
            if (n := counts["findings_resolved"])
            else []
        ),
        f"removed {len(files)} files: {', '.join(files) or 'none'}",
        f"backup in {backup.relative_to(run.root).as_posix()}/",
        *(
            f"document rechecked: doc_id {doc['doc_id']} {doc['file']} is {doc['status']}"
            for doc in rechecked
        ),
    ]

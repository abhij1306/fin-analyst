"""`fin document sources|delete-source`: list a company's diligence source files, and remove one
that should not have been loaded (the wrong company, engagement, period or file). It is fin's
reading that is fixed: what the company filed is not changed, and an earlier file the wrong one
superseded is current again, and a file held only because it has the removed one's data
(`fin.diligence.overlap`) loads.

In one transaction: the file's rows in every table that holds its `file_id` (`SOURCE_FILE_TABLES`;
a test fails when a new table with a source file_id is not listed), its findings and its
`source_files` row. The results of runs that read it (`DERIVED`: forensic flags, reconciliation
and sample lines) stay as they were run and are named with the command that runs them again. Earlier
readings of the same bytes go with it. The other files it superseded are loaded again (held while a
finding holds them) and their superseded findings open again for the user to review; a folder does
not load the file again by itself (`fin.intake.store.forget`); the bank checks run again over the
statements left. Its archived copy and saved bank parse go unless
another load uses them. Everything is backed up first and one `deletions` audit row is
appended (`fin.removal`). An approved gate whose inputs change reopens on its own
(`fin.diligence.gates`)."""

from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DependencyMissing, EngagementState
from fin.audit.logger import Run
from fin.db.conn import connect, transaction
from fin.db.rows import fetch_dicts
from fin.diligence import bank_checks, overlap
from fin.diligence.loading import hold, release
from fin.findings import set_status
from fin.intake.store import forget
from fin.paths import company_db_path
from fin.removal import back_up, existing, remove_files, unused

SOURCE_FILE_TABLES = (
    "bank_lines",
    "bank_statements",
    "fixed_asset_lines",
    "gst_returns",
    "gstr2b_lines",
    "ledger_blocks",
    "ledger_entries",
    "orderbook_lines",
    "payroll_lines",
    "payroll_units",
    "register_lines",
    "stock_lines",
    "trial_balance",
)
DERIVED = {
    "forensic_flags": "forensic flags (`fin forensic run`)",
    "recon_match_lines": "reconciliation lines (`fin reconcile`)",
    "sample_lines": "sample lines (`fin sample`)",
}
OWN_FILE_IDS = ("disclosure_files", "disclosures", "operating_figures",
                "operating_files", "expense_note_lines", "table_files", "table_sheets")  # fmt: skip


def _file(con: duckdb.DuckDBPyConnection, company: str, file_id: int) -> dict[str, Any]:
    """The source file with its engagement's status. E001 when there is none; E803 when its
    engagement is closed (what it signed off stays as it was)."""
    found = fetch_dicts(
        con,
        "SELECT s.*, e.status AS engagement_status FROM source_files s "
        "JOIN engagement e USING (engagement_id) WHERE s.file_id = ?",
        [file_id],
    )
    if not found:
        raise DependencyMissing(
            f"{company} has no source file {file_id} (fin document sources {company}); "
            "nothing deleted"
        ).with_context(file_id=file_id)
    if found[0]["engagement_status"] != "open":
        raise EngagementState(
            f"source file {file_id} belongs to engagement #{found[0]['engagement_id']}, which is "
            "closed: its files stay as they were signed off; nothing deleted"
        )
    return found[0]


def _delete_rows(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file: dict[str, Any]
) -> tuple[dict[str, int], list[str], list[int]]:
    """Delete the file's rows; the count per table, the files it superseded, current again, and
    the held files that load now."""
    file_id = file["file_id"]
    readings = con.execute(
        "SELECT file_id FROM source_files WHERE superseded_by = ? AND sha256 = ? "
        "AND status = 'superseded'",
        [file_id, file["sha256"]],
    ).fetchall()
    gone = [file_id, *(i for (i,) in readings)]
    counts = {
        table: len(
            con.execute(
                f"DELETE FROM {table} WHERE list_contains(?::INTEGER[], file_id) RETURNING 1",  # noqa: S608
                [gone],
            ).fetchall()
        )
        for table in (*SOURCE_FILE_TABLES, "findings")
    }
    for table in DERIVED:
        counts[table] = len(
            con.execute(f"SELECT 1 FROM {table} WHERE file_id = ?", [file_id]).fetchall()  # noqa: S608
        )
    con.execute("DELETE FROM source_files WHERE list_contains(?::INTEGER[], file_id)", [gone])
    restored = con.execute(
        "UPDATE source_files SET status = 'loaded', superseded_by = NULL "
        "WHERE list_contains(?::INTEGER[], superseded_by) AND status = 'superseded' "
        "RETURNING file_id, file_name",
        [gone],
    ).fetchall()
    reopened = con.execute(
        "SELECT finding_id FROM findings WHERE status = 'superseded' "
        "AND list_contains(?::INTEGER[], file_id)",
        [[r[0] for r in restored]],
    ).fetchall()
    set_status(run, company, con, [i for (i,) in reopened], "open")
    counts["findings_reopened"] = len(reopened)
    for restored_id, _ in restored:
        hold(con, {"file_id": restored_id})
    forget(con, file["sha256"])
    waiting = con.execute(
        "SELECT DISTINCT s.file_id FROM source_files s JOIN findings f USING (file_id) "
        "WHERE s.status = 'held' AND s.engagement_id = ? AND f.check_name = ? "
        "AND f.status = 'open' ORDER BY s.file_id",
        [file["engagement_id"], overlap.CHECK],
    ).fetchall()
    released = [i for (i,) in waiting if release(run, company, con, i) == "loaded"]
    if file["kind"] == "bank":
        bank_checks.record_all(run, company, con, file["engagement_id"])
    return counts, [f"{name} (file_id {i})" for i, name in restored], released


SOURCES = """
SELECT file_id, kind, period, status, file_name, profile, profile_sha256, unit_from, ingested_at,
    engagement_id
FROM source_files
WHERE engagement_id = (SELECT max(engagement_id) FROM engagement)
ORDER BY file_id
"""


def list_sources(root: Path, company: str) -> list[dict[str, Any]]:
    """The latest engagement's source files, with the profile each was read with, its sha256 (`fin
    profile show <sha256>` gives that text) and where its unit came from."""
    db = company_db_path(root, company)
    if not db.is_file():
        return []
    with connect(db) as con:
        return fetch_dicts(con, SOURCES)


def format_source(row: dict[str, Any]) -> str:
    """One source file's line; a file loaded without a recorded profile hash says so."""
    sha256 = row["profile_sha256"]
    return (
        f"file_id {row['file_id']} {row['kind']} {row['period']} {row['status']}: "
        f"{row['file_name']}; profile {row['profile']} "
        f"(sha256 {sha256[:12] if sha256 else 'not recorded'}), unit from {row['unit_from']}"
    )


def delete_source(run: Run, company: str, file_id: int) -> list[str]:
    """Back up, remove and record one source file; the lines to show. E001, E803."""
    db = company_db_path(run.root, company)
    if not db.is_file():
        raise DependencyMissing(f"no database for company {company!r}; nothing to delete")
    with connect(db) as con:
        file = _file(con, company, file_id)
        parses = con.execute(
            "SELECT parse_path FROM bank_statements WHERE file_id = ?", [file_id]
        ).fetchall()
    paths = existing(run.root, {file["archive_path"], *(p for (p,) in parses)})
    backup = back_up(run, company, paths)
    with connect(db, write=True) as con, run.holding(), transaction(con):
        counts, restored, released = _delete_rows(run, company, con, file)
        files = unused(con, paths)
    remove_files(run, company, files, counts, backup)
    name = f"{file['file_name']} ({file['kind']} {file['period']}, file_id {file_id})"
    run.event("delete", f"{company}/{name}: removed", context={"removed": files})
    rows = sum(v for k, v in counts.items() if k in SOURCE_FILE_TABLES)
    lines = [f"deleted {name}: {rows} rows, {counts['findings']} findings"]
    if restored:
        lines.append(
            f"current again (it had superseded them): {', '.join(restored)}; "
            f"{counts['findings_reopened']} of their findings are open again: "
            f"`fin findings list {company}`"
        )
    if released:
        lines.append(f"no longer held, loaded: file_id {', '.join(map(str, released))}")
    lines += [
        f"{counts[table]} {what} were made from it and stay as run: run them again"
        for table, what in DERIVED.items()
        if counts[table]
    ]
    return [
        *lines,
        f"removed {len(files)} files: {', '.join(files) or 'none'}",
        f"backup in {backup.relative_to(run.root).as_posix()}/",
    ]

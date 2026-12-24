"""What every diligence loader (`fin.diligence.sources`, `.bank`; registers and payroll through
`sources`) shares: refusing a file already loaded, archiving the original, the `source_files` row,
the findings for what was not read (`fin.unread`), holding a file while they are
open and the closing log line. One place, so the loaders stay alike.

A source file with open `not_read`, `period_conflict` or `source_overlap` findings is HELD
(`source_files.status = 'held'`): its rows are stored but every view and check reads
`status = 'loaded'` only, and it supersedes nothing but an earlier held reading of its own bytes.
Accepting its last open finding (`fin findings accept`) releases it: it is loaded, supersedes what
it replaces (`supersede`), and is checked against the other loaded files (`cross_checks`) then."""

import hashlib
import shutil
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from fin import period_conflicts
from fin.audit.errors import DataFolderNotWritable, DuplicateFile
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import utcnow
from fin.diligence import overlap
from fin.extract.file_year import another_year
from fin.extract.profiles import Profile
from fin.findings import record, set_status
from fin.paths import archive_dir
from fin.unread import CHECK, alike


@dataclass(frozen=True)
class Read:
    """The profile a file was read with (its name and sha256 are recorded) and where the unit of
    its amounts came from."""

    profile: Profile
    unit_from: str


@dataclass(frozen=True)
class Loaded:
    """What a load did; `preview` is set for a load that was rolled back (`fin profile propose`,
    `fin.diligence.preview`)."""

    file_id: int
    period: str | None
    lines: list[str]
    preview: dict[str, Any] | None = None
    profile: str | None = None
    profile_sha256: str | None = None
    held: bool = False


def clean_text(value: Any) -> str | None:
    """A cell as text with spaces collapsed (a whole-number float as digits); None when blank."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split()) or None


def archive_target(run: Run, company: str, path: Path, sha256: str) -> str:
    """Where `archive_copy` puts the file, relative to the data folder; nothing is copied."""
    target = archive_dir(run.root, company) / f"{sha256}{path.suffix.lower()}"
    return target.relative_to(run.root).as_posix()


def archive_copy(run: Run, company: str, path: Path, sha256: str) -> str:
    target = archive_dir(run.root, company) / f"{sha256}{path.suffix.lower()}"
    try:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot copy {path} to {target}: {exc}") from exc
    return target.relative_to(run.root).as_posix()


def archive_reading(run: Run, company: str, reading: Path) -> tuple[str, str]:
    """Copy a reading CSV into the company archive (once) as `<sha256>.reading.csv`; its sha256
    and archive path relative to the data folder."""
    sha256 = hashlib.sha256(reading.read_bytes()).hexdigest()
    target = archive_dir(run.root, company) / f"{sha256}.reading.csv"
    try:
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(reading, target)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot copy {reading} to {target}: {exc}") from exc
    return sha256, target.relative_to(run.root).as_posix()


def refuse_duplicate(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    sha256: str,
    *,
    again: bool = False,
    read: tuple[str, str, str] | None = None,
) -> None:
    """E105 when a file with this sha256 is already a source file of this engagement (even a
    superseded one; the message then says how to make its content current again). Source files
    belong to the engagement they were loaded into, so a new engagement loads the same file again
    (DI-8). Another reading of it is no refusal: before the file is read, a held copy, or `again`
    (the user named a profile or answered what the file does not state), waits for the reading;
    then (`read`: its kind, the profile's sha256, the run) only the same reading is refused, unless
    `again` answers a held copy. The new load supersedes the earlier one."""
    kind, profile, run_id = read or (None, None, None)
    earlier = con.execute(
        "SELECT file_id, status, superseded_by, profile_sha256 FROM source_files "
        "WHERE sha256 = $sha256 AND engagement_id = $engagement AND ($kind IS NULL OR "
        "(kind = $kind AND run_id <> $run AND NOT EXISTS (SELECT 1 FROM source_files n "
        "WHERE n.file_id = source_files.superseded_by AND n.run_id = $run))) "
        "ORDER BY status = 'superseded', file_id DESC",
        {"sha256": sha256, "engagement": engagement["engagement_id"], "kind": kind, "run": run_id},
    ).fetchone()
    if earlier is None:
        return
    file_id, status, superseded_by, read_with = earlier
    if status != "superseded" and (
        read_with != profile if read is not None else again or status == "held"
    ):
        return
    if status == "held" and again:
        return
    message = f"{name}: already loaded as source file_id {file_id} (same sha256)"
    if status == "superseded":
        message += (
            f"; it is superseded by file_id {superseded_by}, and fin loads the same bytes once. To "
            "make this content current again, open it, save it as a new file (its bytes change) "
            "and load that"
        )
    raise DuplicateFile(message)


def add_file(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    source: tuple[str, str, str, str],
    covers: tuple[str, str, date, date, Read],
) -> dict[str, Any]:
    """Insert the `source_files` row of a file being loaded; the row (with its file_id).
    `source`: (kind, file name, sha256, archive path); `covers`: (period, basis, first date, last
    date, the profile it was read with and where its unit came from)."""
    (kind, name, sha256, archive), (period, basis, start, end, read) = source, covers
    file: dict[str, Any] = {
        "engagement_id": engagement["engagement_id"],
        "kind": kind,
        "file_name": name,
        "sha256": sha256,
        "archive_path": archive,
        "period": period,
        "period_start": start,
        "period_end": end,
        "basis": basis,
        "profile": read.profile.name,
        "status": "loaded",
        "run_id": run.run_id,
        "ingested_at": utcnow(),
        "profile_sha256": read.profile.sha256,
        "unit_from": read.unit_from,
    }
    row = con.execute(
        f"INSERT INTO source_files ({', '.join(file)}) VALUES ({', '.join('?' for _ in file)}) "
        "RETURNING file_id",
        list(file.values()),
    ).fetchone()
    assert row is not None
    file["file_id"] = int(row[0])
    return file


def record_unread(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    notes: list[dict[str, Any]],
    file: dict[str, Any],
) -> list[str]:
    """Record what was not read as filed as findings on the file; the line to show."""
    named = {"file_name": file["file_name"], "check_name": CHECK, "statement": file["kind"]}
    rows = [{**n, **named, "period": file["period"]} for n in alike(notes)]
    where = f"file_id = ? AND check_name = '{CHECK}'"
    record(run, company, con, rows, where, [file["file_id"]], file["file_id"])
    if not rows:
        return []
    return [
        f"{len(notes)} rows or cells not read as filed (findings, not failures): "
        f"`fin findings list {company}`"
    ]


SUPERSEDE = """
UPDATE source_files SET status = 'superseded', superseded_by = $file_id
WHERE (status = 'held' OR (status = 'loaded' AND NOT $held)) AND engagement_id = $engagement_id
    AND kind = $kind AND file_id <> $file_id
    AND (
        (sha256 = $sha256 AND run_id <> $run_id)
        OR (NOT $held AND list_contains($covered::INTEGER[], file_id))
        OR (
            NOT $held AND NOT list_contains($asked::VARCHAR[], kind) AND period = $period
            AND (NOT starts_with(kind, 'gst')
                OR (period_start >= $period_start AND period_end <= $period_end))
        )
    )
RETURNING file_id
"""
SUPERSEDE_KEYS = ("run_id", "file_id", "engagement_id", "kind", "sha256", "period", "period_start",
                  "period_end")  # fmt: skip


def supersede(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file: dict[str, Any]
) -> list[int]:
    """Mark the files this one replaces superseded, and their findings: another reading of the same
    bytes; the earlier file of the same kind and period (for a GST return, of months it covers);
    for registers and bank statements, which add up, only the held ones it covers
    (`fin.diligence.overlap`). A file that is held itself replaces only an earlier held reading of
    its own bytes, which is in no figure."""
    values = {k: file[k] for k in SUPERSEDE_KEYS}
    values |= {"held": file["status"] == "held"}
    values |= {"covered": overlap.covered(con, file), "asked": list(overlap.ASKED)}
    earlier = [file_id for (file_id,) in con.execute(SUPERSEDE, values).fetchall()]
    if earlier:
        con.execute(
            "UPDATE source_files SET superseded_by = ? WHERE sha256 = ? AND engagement_id = ? "
            "AND status = 'superseded' AND list_contains(?::INTEGER[], superseded_by)",
            [file["file_id"], file["sha256"], file["engagement_id"], earlier],
        )
        ids = con.execute(
            "SELECT finding_id FROM findings WHERE list_contains(?::INTEGER[], file_id) "
            "AND status IN ('open', 'accepted')",
            [earlier],
        ).fetchall()
        set_status(run, company, con, [i for (i,) in ids], "superseded")
    return earlier


def _open_unread(con: duckdb.DuckDBPyConnection, file_id: int) -> int:
    """The file's open findings that hold it: `not_read`, `period_conflict`
    (`fin.period_conflicts`) and `source_overlap` (`fin.diligence.overlap`)."""
    row = con.execute(
        "SELECT count(*) FROM findings WHERE file_id = ? AND list_contains(?, check_name) "
        "AND status = 'open'",
        [file_id, [CHECK, period_conflicts.CHECK, overlap.CHECK]],
    ).fetchone()
    assert row is not None
    return int(row[0])


def hold(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> bool:
    """Hold the file just loaded while it has open findings that hold it (`file['status']` too)."""
    if not _open_unread(con, file["file_id"]):
        return False
    con.execute("UPDATE source_files SET status = 'held' WHERE file_id = ?", [file["file_id"]])
    file["status"] = "held"
    return True


def settle(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file: dict[str, Any]
) -> tuple[list[int], list[str]]:
    """Look for its data in the loaded files, hold the file just loaded when a finding asks for it
    (`hold`) and supersede what it replaces: (the file_ids superseded, the lines to show)."""
    asked = overlap.record_overlaps(run, company, con, file)
    hold(con, file)
    replaced = supersede(run, company, con, file)
    return replaced, [*_about_file(run, con, file, replaced), *asked]


def cross_checks(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file: dict[str, Any]
) -> list[str]:
    """The checks of a file against the other loaded files, run when it loads and again when it
    is released: a fixed-asset register's rate changes, a stock summary against the inventories
    and its movement, a bank statement's overlaps and balance gaps. The lines to show."""
    from fin.diligence import bank_checks, fixed_assets, stock
    from fin.validate.gates import tolerances

    kind, file_id = file["kind"], file["file_id"]
    if kind == "fixed_assets":
        return fixed_assets.rate_findings(run, company, con, file["engagement_id"])
    if kind == "stock":
        tolerance = tolerances(con)["cross_document"]
        return stock.inventory_findings(
            run, company, con, file_id, tolerance
        ) + stock.movement_findings(run, company, con, file_id)
    if kind == "bank":
        checked = bank_checks.record_all(run, company, con, file["engagement_id"])
        return [
            f"{f['message']} (a finding: `fin findings list {company}`)"
            for f in checked.get(file_id, [])
        ]
    return []


def _accept_derived(con: duckdb.DuckDBPyConnection, file_id: int) -> None:
    """A bank statement whose derived-balance findings are all accepted: the user approved the
    derived balance, so `ties` is set to the arithmetic (true by construction); the balance stays
    'derived'."""
    con.execute(
        "UPDATE bank_statements SET ties = (opening_balance + total_credits - total_debits = "
        "closing_balance) WHERE file_id = ? AND ties IS NULL AND NOT EXISTS (SELECT 1 FROM "
        f"findings WHERE file_id = ? AND check_name = '{CHECK}' AND status = 'open' AND finding "
        "IN ('no_opening_balance', 'no_closing_balance'))",
        [file_id, file_id],
    )


def release(run: Run, company: str, con: duckdb.DuckDBPyConnection, file_id: int) -> str:
    """A held file with no open finding that holds it is loaded (and supersedes what it replaces),
    and its `cross_checks` run again; its status now. Its overlaps are looked for again first: the
    files loaded since may hold its data, or the one that did may be deleted. An accepted derived
    bank balance sets `ties`
    (`_accept_derived`); an accepted `period_conflict` then makes the year the export states win
    (`fin.period_conflicts.win`; E202 when that would leave rows of a file still loaded in no
    period)."""
    row = con.execute("SELECT * FROM source_files WHERE file_id = ?", [file_id]).fetchone()
    assert row is not None
    columns = [c[0] for c in con.description or []]
    file = dict(zip(columns, row, strict=True))
    if file["kind"] == "bank":
        _accept_derived(con, file_id)
    if file["status"] != "held":
        return str(file["status"])
    overlap.record_overlaps(run, company, con, file)
    if _open_unread(con, file_id):
        return "held"
    con.execute("UPDATE source_files SET status = 'loaded' WHERE file_id = ?", [file_id])
    file["status"] = "loaded"
    replaced = supersede(run, company, con, file)
    if period_conflicts.file_accepted(con, file_id):
        span = (file["period_start"], file["period_end"])
        period_conflicts.win(run, con, (file["file_name"], None), [span])
    cross_checks(run, company, con, file)
    run.event(
        "findings",
        f"source file_id {file_id} loaded: no finding holds it any more"
        + (f"; supersedes file_id {', '.join(map(str, replaced))}" if replaced else ""),
        file=f"{company}/{file['file_name']}",
    )
    return "loaded"


def _about_file(
    run: Run, con: duckdb.DuckDBPyConnection, file: dict[str, Any], replaced: list[int]
) -> list[str]:
    """What the user should know of the file itself: a name that states another year than the
    content, and the files under another name it takes the place of."""
    covers = (file["period_start"], file["period_end"])
    month = load_config(run.root).fiscal_year_start_month
    line = another_year(file["file_name"], covers, file["period"], month)
    names = con.execute(
        "SELECT DISTINCT file_name FROM source_files WHERE list_contains(?::INTEGER[], file_id) "
        "AND file_name <> ? ORDER BY file_name",
        [replaced, file["file_name"]],
    ).fetchall()
    took = f"replaces {', '.join(n for (n,) in names)}: the same kind and period" if names else None
    return [text for text in (line, took) if text]


def head_line(file: dict[str, Any], company: str, what: str) -> str:
    """The first line of a load: loaded or held as source file_id N (`what`)."""
    if file.get("status") == "held":
        return (
            f"held as source file_id {file['file_id']} ({what}); not in the figures until its "
            f"findings are accepted or fixed (fin findings list {company})"
        )
    return f"loaded as source file_id {file['file_id']} ({what})"


def log_load(
    run: Run, company: str, file: dict[str, Any], lines: list[str], archive: str
) -> Loaded:
    """Count the load and log it (`lines`: what is shown, the head first); the `Loaded`."""
    run.loaded += 1
    run.event(
        "ingest",
        "; ".join(lines),
        file=f"{company}/{file['file_name']}",
        context={
            "file_id": file["file_id"],
            "kind": file["kind"],
            "period": file["period"],
            "archive": archive,
        },
    )
    return Loaded(
        file["file_id"],
        file["period"],
        lines,
        profile=file["profile"],
        profile_sha256=file["profile_sha256"],
        held=file.get("status") == "held",
    )

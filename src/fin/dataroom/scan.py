"""`fin dataroom scan` and `fin dataroom plan` (SPEC-13): walk a folder into a plan; load nothing.

The walk goes through every sub-folder, in name order, leaving out hidden files and folders (a name
starting with ".") and what Office and Windows leave behind (`fin.ingest_read.is_document`), as
`fin ingest` does. A link is listed, never followed. Each file is hashed: the
first path of a content is its plan row and later paths are its duplicates. A .zip archive is
unpacked (`fin.dataroom.unpack`) into `dataroom/<company>/<sha256[:16]>/` in the data folder and its
files are walked as part of it, to `MAX_DEPTH` archives deep; an archive and the archives inside it
share one `[dataroom] archive_limit_mb` budget. Each new file gets its kind (`fin.dataroom.kinds`).

Re-scanning adds only what the plan does not have: a content already in it gains the new path as a
duplicate, nothing else changes. An archive refused for its size is tried again (the user may have
raised the limit), and an unpacked archive's folder is walked again for the archives inside it. The
plan lives in the company database (`dataroom_files`).
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from fin.audit.errors import DataroomFolderInvalid, DataroomPlanMissing, FileUnreadable
from fin.audit.logger import Run
from fin.config import Config
from fin.dataroom.kinds import ARCHIVE_SUFFIXES, REASONS, FileKind, kind_of, unusable
from fin.dataroom.unpack import Budget, unpack
from fin.db.conn import connect, transaction
from fin.db.schema import ensure_database
from fin.diligence.bank_mask import mask_name
from fin.diligence.mask import Masker
from fin.ingest_read import is_document
from fin.paths import company_db_path, dataroom_dir
from fin.periods import Calendar, read
from fin.wording import no_dataroom_plan

MAX_DEPTH = 3
TOO_LARGE = REASONS["archive_too_large"][0]
NO_STATEMENT = REASONS["pdf_no_statement"][0]
COLUMNS = (
    "file_id, sha256, folder, path, location, kind, profile, period, reason, next_step, "
    "duplicates, proposed_kind, proposed_profile, proposal_reason, approved, status, outcome"
)


@dataclass(frozen=True)
class PlanRow:
    file_id: int
    sha256: str | None
    folder: str
    path: str
    location: str
    kind: str
    profile: str | None
    period: str | None
    reason: str | None
    next_step: str | None
    duplicates: list[str]
    proposed_kind: str | None
    proposed_profile: str | None
    proposal_reason: str | None
    approved: bool
    status: str
    outcome: str | None
    loaded_as: str | None = None
    needs_engagement: bool = False

    @property
    def in_store(self) -> bool:
        """Loaded, or held: its content is in the company database (a held document waits on its
        findings, not on another load)."""
        return self.status in ("loaded", "held")

    @property
    def load_kind(self) -> tuple[str, str | None]:
        """(kind, profile) the load uses: the proposal the user confirmed, else the scan's."""
        if self.proposed_kind is not None:
            return self.proposed_kind, self.proposed_profile
        return self.kind, self.profile


@dataclass
class Scan:
    company: str
    folder: Path
    new: int = 0
    duplicates: int = 0


@dataclass
class _Walk:
    """What one scan carries through the walk."""

    run: Run
    config: Config
    con: duckdb.DuckDBPyConnection
    scan: Scan
    cal: Calendar


def room_folder(root: Path, folder: Path) -> Path:
    """The data room's folder, resolved. E814 when it is not a folder or holds the data folder
    `root`."""
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise DataroomFolderInvalid(f"{folder} is not a folder").with_context(folder=str(folder))
    if root.resolve().is_relative_to(folder):
        raise DataroomFolderInvalid(
            f"{folder} holds the data folder {root}: scan the data room's own folder"
        ).with_context(folder=str(folder))
    return folder


def scan(run: Run, config: Config, company: str, folder: Path) -> Scan:
    """Walk `folder` and add what is new to the company's plan. E814 when the folder cannot be
    scanned; E003 when an archive cannot be unpacked into the data folder."""
    folder = room_folder(run.root, folder)
    path = company_db_path(run.root, company)
    ensure_database(path, "company")
    result = Scan(company, folder)
    with connect(path, write=True) as con, transaction(con):
        state = _Walk(run, config, con, result, read(con, config.fiscal_year_start_month))
        _walk(state, folder, "", 0, None)
    run.event("dataroom", f"scanned {folder}: {result.new} new, {result.duplicates} duplicates")
    return result


def _walk(state: _Walk, folder: Path, shown: str, depth: int, budget: Budget | None) -> None:
    """Every entry under `folder`; `shown` is the shown path of the folder ("" at the top);
    `budget`: what archives found here may still unpack to (None outside any archive: each top-level
    archive starts a budget of `[dataroom] archive_limit_mb`)."""
    for entry in sorted(folder.iterdir(), key=lambda p: p.name):
        if not is_document(entry):
            continue
        name = f"{shown}{entry.name}"
        if entry.is_symlink():
            _add(state, None, name, entry, unusable("link"))
        elif entry.is_dir():
            _walk(state, entry, f"{name}/", depth, budget)
        else:
            _file(state, entry, name, depth, budget)


def _file(state: _Walk, entry: Path, name: str, depth: int, budget: Budget | None) -> None:
    sha256 = _sha256(entry)
    known = _known(state, sha256, name)
    if entry.suffix.lower() not in ARCHIVE_SUFFIXES:
        if known is None or _years_since(state, known):
            cal = Calendar(state.cal.start_month, state.cal.defined)
            kind = kind_of(entry, cal, state.run.root)
            if known is None:
                _add(state, sha256, name, entry, kind)
            else:
                _reclassified(state, known[0], kind)
        return
    if known is not None and known[1] not in (None, TOO_LARGE):
        return
    if known is None and depth >= MAX_DEPTH:
        _add(state, sha256, name, entry, unusable("archive_depth", "archive"))
        return
    _archive(state, entry, name, depth, budget, sha256, known)


def _archive(
    state: _Walk,
    entry: Path,
    name: str,
    depth: int,
    budget: Budget | None,
    sha256: str,
    known: tuple[int, str | None] | None,
) -> None:
    """Unpack the archive (or find it unpacked) and walk what it holds with what is left of the
    budget; a new archive is added to the plan, a known one refused for its size is cleared once it
    unpacks."""
    if budget is None:
        budget = Budget(state.config.archive_limit_mb * 1024 * 1024)
    target = dataroom_dir(state.run.root, state.scan.company) / sha256[:16]
    reason = unpack(entry, target, budget)
    if known is None:
        _add(state, sha256, name, entry, FileKind("archive", reason=reason))
    elif reason is None and known[1] is not None:
        state.con.execute(
            "UPDATE dataroom_files SET reason = NULL, next_step = NULL WHERE file_id = ?",
            [known[0]],
        )
    if reason is None:
        _walk(state, target, f"{name}/", depth + 1, budget)
    else:
        state.run.event("dataroom", f"{name}: refused ({reason})", level="warning", file=entry.name)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
    except OSError as exc:
        raise FileUnreadable(f"{path.name}: {exc}") from exc
    return digest.hexdigest()


def _years_since(state: _Walk, known: tuple[int, str | None]) -> bool:
    """Whether a planned PDF no statement could be read from was scanned before a year was
    defined (its columns may line up now)."""
    if known[1] != NO_STATEMENT:
        return False
    row = state.con.execute(
        "SELECT count(*) FROM dataroom_files f, defined_years d WHERE f.file_id = ? "
        "AND f.status = 'planned' AND d.run_id > f.run_id",
        [known[0]],
    ).fetchone()
    return bool(row and row[0])


def _reclassified(state: _Walk, file_id: int, kind: FileKind) -> None:
    """A PDF no statement could be read from, scanned again after the company's years changed:
    its plan row says what it is when it reads now; either way it is not tried again until another
    year is defined."""
    if kind.reason is not None:
        state.con.execute(
            "UPDATE dataroom_files SET run_id = ? WHERE file_id = ?", [state.run.run_id, file_id]
        )
        return
    state.con.execute(
        "UPDATE dataroom_files SET kind = ?, profile = ?, period = ?, reason = NULL, "
        "next_step = NULL, run_id = ? WHERE file_id = ?",
        [kind.kind, kind.profile, kind.period, state.run.run_id, file_id],
    )


def _known(state: _Walk, sha256: str, name: str) -> tuple[int, str | None] | None:
    """(file_id, reason) of the plan row with this content, or None: `name` is added as a
    duplicate unless listed."""
    row = state.con.execute(
        "SELECT file_id, folder, path, duplicates, reason FROM dataroom_files WHERE sha256 = ?",
        [sha256],
    ).fetchone()
    if row is None:
        return None
    file_id, folder, path, duplicates, reason = row
    if (folder, path) != (str(state.scan.folder), name) and name not in duplicates:
        state.con.execute(
            "UPDATE dataroom_files SET duplicates = list_append(duplicates, ?) WHERE file_id = ?",
            [name, file_id],
        )
        state.scan.duplicates += 1
    return file_id, reason


def _add(state: _Walk, sha256: str | None, name: str, location: Path, kind: FileKind) -> None:
    if (
        sha256 is None
        and state.con.execute(
            "SELECT 1 FROM dataroom_files WHERE sha256 IS NULL AND location = ?", [str(location)]
        ).fetchone()
    ):
        return
    if kind.kind == "bank":
        mask_name(Masker(state.con, state.run.run_id), name)
    reason, step = REASONS[kind.reason] if kind.reason else (None, None)
    state.con.execute(
        "INSERT INTO dataroom_files (sha256, folder, path, location, kind, profile, period, "
        "reason, next_step, duplicates, run_id, scanned_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, [], ?, ?)",
        [
            sha256,
            str(state.scan.folder),
            name,
            str(location),
            kind.kind,
            kind.profile,
            kind.period,
            reason,
            step,
            state.run.run_id,
            datetime.now(UTC).replace(tzinfo=None),
        ],
    )
    state.scan.new += 1


def read_plan(root: Path, company: str) -> list[PlanRow]:
    """The company's plan, in the order the files were found. E815 when it has none."""
    path = company_db_path(root, company)
    rows = []
    if path.is_file():
        with connect(path) as con:
            rows = plan_of(con)
    if not rows:
        raise DataroomPlanMissing(no_dataroom_plan(company))
    return rows


_OPEN = "(SELECT max(engagement_id) FROM engagement WHERE status = 'open')"
_LOADED_AS = f"""coalesce(
    (SELECT 'doc_id ' || min(d.doc_id) FROM documents d WHERE d.sha256 = p.sha256),
    (SELECT 'source file_id ' || min(s.file_id) FROM source_files s
        WHERE s.sha256 = p.sha256 AND s.engagement_id = {_OPEN})
)"""
_STATUS = f"""CASE WHEN p.status IN ('planned', 'loaded') AND EXISTS (SELECT 1 FROM documents d
        WHERE d.sha256 = p.sha256 AND d.status = 'held') THEN 'held'
    WHEN p.status = 'loaded' AND {_OPEN} IS NOT NULL
    AND EXISTS (SELECT 1 FROM source_files s WHERE s.sha256 = p.sha256)
    AND NOT EXISTS (SELECT 1 FROM source_files s WHERE s.sha256 = p.sha256
        AND s.engagement_id = {_OPEN})
    THEN 'planned' ELSE p.status END"""
_COMPANY_KINDS = "('statements', 'reference_databook', 'archive', 'unknown')"
_NEEDS = f"({_OPEN} IS NULL AND coalesce(p.proposed_kind, p.kind) NOT IN {_COMPANY_KINDS})"


def plan_of(con: duckdb.DuckDBPyConnection) -> list[PlanRow]:
    """The plan in an open company database, in the order the files were found (may be empty).
    `loaded_as` names the document or source file that already holds a row's content; a row whose
    content is a held document is `held`, not loaded. Source files belong to their engagement
    (DI-8): a row loaded as a source file of an earlier engagement is `planned` again while a new
    engagement is open, so it loads into that one. `needs_engagement`: a diligence kind while no
    engagement is open (its load would be refused with E803)."""
    select = COLUMNS.replace(", status,", f", {_STATUS} AS status,")
    rows = con.execute(
        f"SELECT {select}, {_LOADED_AS}, {_NEEDS} FROM dataroom_files p ORDER BY file_id"
    ).fetchall()
    return [PlanRow(*row) for row in rows]


def plan_json(rows: list[PlanRow]) -> str:
    return json.dumps([asdict(row) for row in rows], indent=2)


def plan_groups(rows: list[PlanRow]) -> tuple[list[PlanRow], list[PlanRow], list[PlanRow]]:
    """(the files fin can use, the archives unpacked, what will be skipped)."""
    usable = [r for r in rows if r.kind != "archive" and (r.reason is None or r.proposed_kind)]
    archives = [r for r in rows if r.reason is None and r.kind == "archive"]
    skipped = [r for r in rows if r.reason is not None and not r.proposed_kind]
    return usable, archives, skipped


def awaiting_approval(rows: list[PlanRow]) -> list[PlanRow]:
    """The files fin can use that the user has not approved and that are not loaded yet (a failed
    load can be approved again, as `fin.dataroom.load.waiting` loads every approved row not
    loaded). A file whose content is already loaded (from the inbox, say) is not waiting."""
    usable, _, _ = plan_groups(rows)
    return [r for r in usable if not r.approved and not r.in_store and r.loaded_as is None]


def format_plan(company: str, rows: list[PlanRow]) -> str:
    """The plan as text: the files fin can use, the archives, then what will be skipped (with the
    assistant's proposed kind where there is one)."""
    usable, archives, skipped = plan_groups(rows)
    approved = sum(1 for r in usable if r.approved)
    lines = [
        f"data-room plan for {company}: {len(usable)} to load ({approved} approved), "
        f"{len(skipped)} skipped"
    ]
    for r in usable:
        lines.append(f"  [{r.file_id}] {r.path}: {_described(r)}; {_state(r)}")
        lines.extend(f"      duplicate: {d}" for d in r.duplicates)
    lines.extend(f"  [{r.file_id}] {r.path}: archive, unpacked" for r in archives)
    if skipped:
        lines.append("skipped (fin cannot use these):")
    for r in skipped:
        shown = r.path if r.kind == "unknown" else f"{r.path} ({r.kind})"
        lines.append(f"  [{r.file_id}] {shown}: {r.reason}. Next: {r.next_step}")
    return "\n".join(lines)


def _described(r: PlanRow) -> str:
    kind, profile = r.load_kind
    detail = ", ".join(x for x in (profile and f"profile {profile}", r.period) if x)
    text = kind + (f" ({detail})" if detail else "")
    if r.proposed_kind:
        text += f", proposed by the assistant: {r.proposal_reason} (fin: {r.reason})"
    return text


def _state(r: PlanRow) -> str:
    if r.status == "held" and r.loaded_as is not None:
        return f"held as {r.loaded_as}: its findings wait for the user (fin findings list)"
    if r.status != "planned":
        return f"{r.status}: {r.outcome}"
    if r.loaded_as is not None:
        return f"already loaded as {r.loaded_as}: nothing to approve"
    state = "approved" if r.approved else "not approved"
    if r.needs_engagement:
        state += "; needs an open engagement to load (fin engagement open)"
    return state

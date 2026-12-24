"""`fin ingest <co> [<file or folder>]` (docs/product.md, "Loading a folder"): the one way files
come into fin. Without a path it takes the company's inbox folder and every folder given before."""

from dataclasses import replace
from pathlib import Path

from fin.audit.errors import EXIT_FAILURES, DuplicateFile, FileUnreadable, UnsupportedFormat
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import current_views
from fin.ingest import Outcome
from fin.ingest_read import GivenUnit, sha256_of
from fin.intake import store
from fin.intake.kinds import AS_TABLES, REASONS
from fin.intake.load import TABLES, Load, for_tables, load, load_tables, to_load
from fin.intake.report import DATABOOK, Report
from fin.intake.store import File, Loads
from fin.intake.walk import Walk, taken_in, walk
from fin.paths import company_db_path, inbox_dir
from fin.periods import calendar_for
from fin.plain.load import TABLE, load_table
from fin.services.ingest import discard_if_empty, ensure_company_db
from fin.status import waiting_for_user

NOTHING = Loads({}, set(), False)
NOT_HERE = ("google_link", "online_only", "empty", "link")


def folders(root: Path, company: str) -> list[Path]:
    """The folders `fin ingest <co>` takes: the inbox and those given before that are there; when
    none is, the one to say so of."""
    inbox = inbox_dir(root, company)
    given = _given(root, company)
    return [f for f in (inbox, *given) if f.is_dir()] or [*given, inbox][:1]


def missing(root: Path, company: str) -> list[str]:
    """The folders given before that are not there now (moved, renamed, a drive not connected)."""
    return [str(f) for f in _given(root, company) if not f.is_dir()]


def _given(root: Path, company: str) -> list[Path]:
    path = company_db_path(root, company)
    if not path.is_file():
        return []
    current_views(path)
    with connect(path) as con:
        given = store.folders(con)
    inbox = inbox_dir(root, company).resolve()
    return [f for f in map(Path, given) if f != inbox]


def recognised(run: Run, company: str, path: Path) -> tuple[list[File], Loads]:
    """The files at `path` with their kinds, and where each content is loaded; writes nothing to a
    database."""
    config = load_config(run.root)
    known: dict[str, File] = {}
    done = NOTHING
    db = company_db_path(run.root, company)
    if db.is_file():
        current_views(db)
        with connect(db) as con:
            known, done = store.remembered(con), store.loads(con)
    cal = calendar_for(run.root, company, config.fiscal_year_start_month)
    state = Walk(run, config, company, cal, known, done.where.keys())
    return walk(state, taken_in(run.root, path)), done


def take_in(
    run: Run, company: str, path: Path, *, force: bool = False, check: bool = False
) -> Report:
    """Recognise every file at `path` and load what is new; with `check` load nothing."""
    path = taken_in(run.root, path)
    created = not check and ensure_company_db(run.root, company)
    try:
        files, before = recognised(run, company, path)
        if check:
            return Report(company, f"in {path}", files, before, {}, check=True)
        with connect(company_db_path(run.root, company), write=True) as con:
            store.store(run, con, files, path if path.is_dir() else None)
        todo = to_load(files, before, force=force)
        done = load(run, load_config(run.root), company, todo, force=force)
        done |= load_tables(run, company, for_tables(files, before))
        run.event("intake", f"{path}: {len(files)} files, {len(done)} taken in")
    finally:
        if created:
            discard_if_empty(run.root, company)
    waiting = waiting_for_user(run, company)
    return Report(company, f"in {path}", files, before, done, waiting)


def in_unit(run: Run, company: str, unit: GivenUnit) -> Report:
    """Load every file held because it states no unit again, in the unit the user gave for them."""
    db = company_db_path(run.root, company)
    files: list[File] = []
    alone: list[str] = []
    if db.is_file():
        current_views(db)
        with connect(db) as con:
            files, alone = store.without_unit(con)
    same = [f for f in files if _unchanged(f)]
    changed = [f.name for f in files if f not in same]
    ready = Loads({}, set(), True)
    done = load(run, load_config(run.root), company, to_load(same, ready), unit=unit)
    run.event("intake", f"{len(done)} files loaded again in {unit.unit}")
    said = f"that state no unit, now in {unit.unit}"
    if alone:
        said += f" (loaded with --kind, so give the path, --kind and --unit: {', '.join(alone)})"
    if changed:
        said += f" (changed or moved since, so `fin ingest {company}` first: {', '.join(changed)})"
    return Report(company, said, same, ready, done, waiting_for_user(run, company))


def _unchanged(file: File) -> bool:
    """Whether the file is where it was taken in, with the content it had then."""
    path = Path(file.location)
    return path.is_file() and sha256_of(path) == file.sha256


def take_file(run: Run, company: str, path: Path) -> Load:
    """Recognise one file the user names and load it. One no kind reads is stored as plain tables;
    any other fin cannot name is read as statements, so its failure says what could not be read."""
    path = taken_in(run.root, path)
    created = ensure_company_db(run.root, company)
    try:
        [file], before = recognised(run, company, path)
        if file.reason in NOT_HERE:
            return Load(_not_here(run, file))
        with connect(company_db_path(run.root, company), write=True) as con:
            store.store(run, con, [file], None)
        if file.reason in AS_TABLES and file.sha256 not in before.where:
            return _tables(run, company, path, str(file.reason))
        named = file if file.reason is None else replace(file, kind="statements")
        return load(run, load_config(run.root), company, [named])[file.location]
    finally:
        if created:
            discard_if_empty(run.root, company)


def _tables(run: Run, company: str, path: Path, reason: str) -> Load:
    """Store a file no kind reads as plain tables: what they are, and what would load it as its
    kind."""
    why, step = REASONS[reason]
    try:
        said = load_table(run, company, path).lines
    except DuplicateFile:
        run.skipped += 1
        said = ["already stored as plain tables (`fin status --full` lists them)"]
    step = step.replace("<company>", company)
    lines = (*said[1:], f"next: {step}")
    return Load(Outcome(f"{why}; {said[0]}", TABLES, next=step), lines)


def named_kind(run: Run, company: str, path: Path) -> tuple[str | None, str | None]:
    """The kind and column profile `take_file` would load a file as; (None, None) when it reads it
    as statements."""
    [file], before = recognised(run, company, path)
    if file.reason in AS_TABLES and file.sha256 not in before.where:
        return TABLE, None
    apart = file.of_engagement or file.kind == DATABOOK
    return (file.kind, file.profile) if apart else (None, None)


def _not_here(run: Run, file: File) -> Outcome:
    """A file whose content is not on this disk: its failure and the user's next step."""
    why, step = REASONS[str(file.reason)]
    exc = UnsupportedFormat(why) if file.reason == "google_link" else FileUnreadable(why)
    run.failed += 1
    run.failure_codes.append(exc.code)
    run.exit_code = EXIT_FAILURES
    run.log_error("intake", f"{file.name}: {why}", exc.code)
    return Outcome(f"failed ({exc})\n  next: {step}", "failed", exc.code, next=step)

"""Load what a folder has that is not loaded yet, all under the run of the command, each file in its
own transaction: statements first, then trial balances before the Ledger Vouchers checked against
them, then the other kinds, then third parties' databooks (as references, `fin reference add`,
named by their path in the folder). What no kind reads is stored as plain tables last, when the
names to mask are known (`fin.plain.load`). A file that fails is recorded and the next one loads.
A content is loaded once, whatever copies the folder holds. Gates reopen as on any
ingest."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from fin.audit.errors import EXIT_FAILURES, DuplicateFile, FinError
from fin.audit.logger import Run
from fin.config import Config
from fin.db.conn import connect
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.ingest import Outcome, ingest_file
from fin.ingest_read import GivenUnit
from fin.intake.kinds import AS_TABLES
from fin.intake.store import File, Loads, outcome
from fin.map.dictionary import load_label_map
from fin.map.review import write_pending
from fin.paths import company_db_path
from fin.plain.load import load_all
from fin.plain.load import replace as replace_tables
from fin.reference.store import add_reference

TABLES = "as plain tables"
LOAD_ORDER = ("statements", "trial_balance", "ledger_vouchers", "registers", "payroll", "bank")
LOAD_ORDER += ("orderbook", "gst", "fixed_assets", "stock", "reference_databook")


@dataclass(frozen=True)
class Load:
    """What loading one file did: its outcome, and the lines a source load printed after the
    first; `tables`: the plain tables it is stored as, or its sheets no kind reads."""

    outcome: Outcome
    lines: tuple[str, ...] = ()
    tables: int = 0


def to_load(files: Iterable[File], done: Loads, *, force: bool = False) -> list[File]:
    """The files to load now, in load order: usable, each content once, not loaded yet (`force`:
    statements loaded before too), and a source export only while an engagement is open."""
    return sorted(
        (
            f
            for f in _each_once(files)
            if f.usable
            and (f.sha256 not in done.where or (force and f.kind == "statements"))
            and (done.engagement or not f.of_engagement)
        ),
        key=lambda f: LOAD_ORDER.index(f.kind),
    )


def _each_once(files: Iterable[File]) -> list[File]:
    first: dict[str | None, File] = {}
    for f in files:
        first.setdefault(f.sha256, f)
    return list(first.values())


def for_tables(files: Iterable[File], done: Loads) -> list[File]:
    """The files to store as plain tables now: no kind reads them, each content once, not stored
    yet nor deleted by the user."""
    return [
        f
        for f in _each_once(files)
        if f.reason in AS_TABLES
        and not f.removed
        and f.sha256 not in done.where.keys() | done.tables
    ]


def load_tables(run: Run, company: str, files: list[File]) -> dict[str, Load]:
    """Store each file as plain tables; what each came to, by location."""
    stored = load_all(run, company, [(Path(f.location), str(f.sha256)) for f in files])
    out = {}
    for file, (count, error) in zip(files, stored, strict=True):
        said = Outcome(f"stored as {count} plain tables", TABLES)
        if error is not None:
            run.failed += 1
            run.failure_codes.append(error.code)
            run.exit_code = EXIT_FAILURES
            run.log_error("ingest", f"{file.name}: {error.message}", error.code, error.context)
            said = Outcome(f"failed ({error})", "failed", error.code)
        out[file.location] = Load(said, tables=count)
    if files:
        with connect(company_db_path(run.root, company), write=True) as con:
            for file in files:
                said = out[file.location].outcome
                outcome(con, file.sha256, said.text if said.state == "failed" else None)
    return out


def load(
    run: Run,
    config: Config,
    company: str,
    todo: list[File],
    *,
    force: bool = False,
    unit: GivenUnit | None = None,
) -> dict[str, Load]:
    """Load each file (`unit`: the one the user gave for source files that state none); what each
    came to, by location."""
    out: dict[str, Load] = {}
    if not todo:
        return out
    labels = load_label_map(run.root, company)
    for file in todo:
        if file.kind == "statements":
            path = Path(file.location)
            done = Load(ingest_file(run, config, company, path, labels, force=force))
        else:
            done = _source(run, config, company, file, unit)
        failure = done.outcome.text if done.outcome.state == "failed" else None
        with connect(company_db_path(run.root, company), write=True) as con:
            outcome(con, file.sha256, failure)
        if done.outcome.state in ("loaded", "held") and file.kind != "reference_databook":
            parts = done.outcome.skipped_sheets
            rest = replace_tables(run, company, Path(file.location), str(file.sha256), parts)
            done = replace(done, tables=rest)
        out[file.location] = done
    write_pending(run, company)
    return out


def _source(
    run: Run, config: Config, company: str, file: File, unit: GivenUnit | None = None
) -> Load:
    """Load one source export or third party's databook."""
    path = Path(file.location)
    try:
        if file.kind == "reference_databook":
            added = add_reference(run, config, company, path, file.name)
            run.loaded += 1
            return Load(Outcome(added.line, "loaded"))
        if file.kind == "bank":
            loaded = ingest_bank(run, config, company, path, file.profile)
        else:
            named = None if file.kind == "gst" else file.profile
            loaded = ingest_source(run, config, company, path, file.kind, named, given=unit)
    except DuplicateFile as exc:
        run.skipped += 1
        run.event("ingest", exc.message, level="warning", code=exc.code, file=file.name)
        return Load(Outcome(str(exc), "skipped", exc.code))
    except FinError as exc:
        run.failed += 1
        run.failure_codes.append(exc.code)
        run.exit_code = EXIT_FAILURES
        run.log_error("ingest", f"{file.name}: {exc.message}", exc.code, exc.context)
        step = exc.what_to_do(company=company, file=file.name)
        return Load(Outcome(f"failed ({exc})", "failed", exc.code, next=step))
    done = Outcome(loaded.lines[0], "held" if loaded.held else "loaded")
    if loaded.period:
        done = replace(done, periods=(loaded.period,))
    return Load(done, tuple(loaded.lines[1:]))

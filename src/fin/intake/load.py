"""Load what a folder has that is not loaded yet, all under the run of the command, each file in its
own transaction: statements first, then trial balances before the Ledger Vouchers checked against
them, then the other kinds, then third parties' databooks (as references, `fin reference add`,
named by their path in the folder). A file that fails is recorded and the next one loads. A content
is loaded once, whatever copies the folder holds. Gates reopen as they do on any ingest."""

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
from fin.intake.store import File, Loads, outcome
from fin.map.dictionary import load_label_map
from fin.map.review import write_pending
from fin.paths import company_db_path
from fin.reference.store import add_reference

LOAD_ORDER = ("statements", "trial_balance", "ledger_vouchers", "registers", "payroll", "bank")
LOAD_ORDER += ("orderbook", "gst", "fixed_assets", "stock", "reference_databook")


@dataclass(frozen=True)
class Load:
    """What loading one file did: its outcome, and the lines a source load printed after the
    first."""

    outcome: Outcome
    lines: tuple[str, ...] = ()


def to_load(files: Iterable[File], done: Loads, *, force: bool = False) -> list[File]:
    """The files to load now, in load order: usable, each content once, not loaded yet (`force`:
    statements loaded before too), and a source export only while an engagement is open."""
    first: dict[str | None, File] = {}
    for f in files:
        first.setdefault(f.sha256, f)
    return sorted(
        (
            f
            for f in first.values()
            if f.usable
            and (f.sha256 not in done.where or (force and f.kind == "statements"))
            and (done.engagement or not f.of_engagement)
        ),
        key=lambda f: LOAD_ORDER.index(f.kind),
    )


def load(
    run: Run, config: Config, company: str, todo: list[File], *, force: bool = False
) -> dict[str, Load]:
    """Load each file; what each came to, by location."""
    out: dict[str, Load] = {}
    if not todo:
        return out
    labels = load_label_map(run.root, company)
    for file in todo:
        if file.kind == "statements":
            path = Path(file.location)
            done = Load(ingest_file(run, config, company, path, labels, force=force))
        else:
            done = _source(run, config, company, file)
        failure = done.outcome.text if done.outcome.state == "failed" else None
        with connect(company_db_path(run.root, company), write=True) as con:
            outcome(con, file.sha256, failure)
        out[file.location] = done
    write_pending(run, company)
    return out


def _source(run: Run, config: Config, company: str, file: File) -> Load:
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
            loaded = ingest_source(run, config, company, path, file.kind, named)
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

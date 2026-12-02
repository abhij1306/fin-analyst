"""Loading one file as the kind the user states (docs/product.md, SPEC-03, SPEC-23 rows 1 and 7):
`fin ingest <co> <file> --kind <kind>` and the Files screen's **Load as** call `load_source`, and
Load as also loads statements with a reading (`fin ingest --reading`) and operating figures from
their reading (`fin figures load`, `fin.figures.load`). fin never guesses the kind: the user or
the assistant names it, and a file no kind reads is loaded as plain tables (`table`,
`fin.plain.load`) only when one of them says so. A reading is a CSV in review/<company>/, where
the assistant writes one and where an uploaded .csv goes."""

from pathlib import Path

from fin.audit.errors import UiActionInvalid
from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.loading import Loaded
from fin.diligence.sources import ingest_source
from fin.extract.profiles import KINDS
from fin.figures.load import format_load
from fin.figures.load import load as load_figures
from fin.ingest import GivenUnit
from fin.paths import inbox_dir, review_dir
from fin.plain.load import TABLE, load_table, or_table
from fin.services.ingest import discard_if_empty, ensure_company_db, ingest_files
from fin.services.result import ActionResult, Progress, perform
from fin.wording import cut

STATEMENTS = "statements"
FIGURES = "operating_figures"
LOAD_KINDS = (STATEMENTS, *KINDS, FIGURES, TABLE)
READ = (STATEMENTS, FIGURES)


def load_source(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | None = None,
    given: GivenUnit | None = None,
) -> Loaded:
    """Load one diligence source file of `kind` (a bank statement through `fin.diligence.bank`),
    or a file as plain tables (`fin.plain.load`, the kind `table`, or a source file no column
    profile reads); a company database this call made is removed again when nothing loaded."""
    created = ensure_company_db(run.root, company)
    config = load_config(run.root)
    try:
        if kind == TABLE:
            return load_table(run, company, path)
        if kind == "bank":
            return ingest_bank(run, config, company, path, profile)
        return or_table(
            run,
            (company, path, kind),
            lambda: ingest_source(run, config, company, path, kind, profile, given=given),
        )
    finally:
        if created:
            discard_if_empty(run.root, company)


def readings(root: Path, company: str) -> list[str]:
    """The reading CSVs in review/<company>/, by name: what Load as offers to read a file with."""
    folder = review_dir(root, company)
    return sorted(p.name for p in folder.glob("*.csv") if p.is_file()) if folder.is_dir() else []


def _in(folder: Path, name: str, what: str) -> Path:
    path = folder / name
    if not name or path.parent.resolve() != folder.resolve() or not path.is_file():
        raise UiActionInvalid(f"{cut(name)} is not {what}; nothing was started")
    return path


def check_load(
    root: Path, company: str, name: str, kind: str, reading: str | None
) -> dict[str, str | None]:
    """Load as, checked before its job starts: `name` a file in inbox/<company>/, `kind` one of
    LOAD_KINDS, `reading` a CSV in review/<company>/ (optional for statements, needed for
    operating figures, none for a diligence kind, which its column profile reads, nor for a
    table, read as it is). E008 otherwise;
    nothing started. The job's arguments."""
    _in(inbox_dir(root, company), name, f"a file in inbox/{company}/")
    if kind not in LOAD_KINDS:
        shown = ", ".join(k.replace("_", " ") for k in LOAD_KINDS)
        raise UiActionInvalid(f"{cut(kind)} is not a kind fin loads ({shown}); nothing was started")
    if reading:
        if kind not in READ:
            how = "as it is" if kind == TABLE else "by its column mapping"
            raise UiActionInvalid(
                f"a {kind.replace('_', ' ')} file is read {how}, not from a reading: choose no "
                "reading; nothing was started"
            )
        _in(review_dir(root, company), reading, f"a reading in review/{company}/")
    elif kind == FIGURES:
        raise UiActionInvalid(
            "operating figures load from the assistant's reading of the file: choose the reading; "
            "nothing was started"
        )
    return {"file": name, "kind": kind, "reading": reading or None}


def load_as(
    root: Path,
    company: str,
    file: str,
    kind: str,
    reading: str | None = None,
    *,
    via: str,
    actor: str,
    progress: Progress | None = None,
) -> ActionResult:
    """Load inbox/<company>/<file> as `kind` (`check_load`): statements as `fin ingest` does
    (with the reading, as `--reading`), a diligence kind or a table as `fin ingest --kind`,
    operating figures as `fin figures load`. E008 (no run) for what `check_load` refuses."""
    check_load(root, company, file, kind, reading)
    path = inbox_dir(root, company) / file
    read = None if reading is None else review_dir(root, company) / reading

    def body(run: Run) -> list[str]:
        if progress is not None:
            progress(f"loading {file} as {kind.replace('_', ' ')}")
        if kind == STATEMENTS:
            return ingest_files(run, [(company, [path])], False, read)
        if kind == FIGURES and read is not None:
            return format_load(company, path, load_figures(run, company, path, read))
        return [f"{company}/{file}: " + "; ".join(load_source(run, company, path, kind).lines)]

    command = "figures load" if kind == FIGURES else "ingest"
    args = {"company": company, "path": f"inbox/{company}/{file}", "kind": kind}
    return perform(root, command, args | {"reading": reading, "via": via, "actor": actor}, body)

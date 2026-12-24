"""Loading one file as the kind the user states (docs/product.md, SPEC-03, SPEC-23 rows 1 and 7):
`fin ingest <co> <file> --kind <kind>` calls `load_source`, which
also loads statements with a reading (`fin ingest --reading`) and operating figures from
their reading (`fin figures load`, `fin.figures.load`). fin never guesses the kind: the user or
the assistant names it, and a file no kind reads is loaded as plain tables (`table`,
`fin.plain.load`) when one of them says so, or when no column profile reads a trial balance,
Ledger Vouchers, fixed-asset register or stock summary. A reading is a CSV in review/<company>/,
where the assistant writes one and where an uploaded .csv goes."""

from dataclasses import replace
from datetime import date
from pathlib import Path

from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.loading import Loaded
from fin.diligence.sources import ingest_source
from fin.ingest import GivenUnit
from fin.ingest_read import sha256_of
from fin.plain.load import TABLE, load_table, or_table
from fin.plain.load import replace as replace_tables
from fin.services.ingest import discard_if_empty, ensure_company_db

STATEMENTS = "statements"
FIGURES = "operating_figures"


def _rest(run: Run, company: str, path: Path) -> list[str]:
    """The file loaded as its kind takes the place of its plain tables, but for the sheets it was
    not read from; the line that says so."""
    count = replace_tables(run, company, path, sha256_of(path))
    return [f"{count} other sheets stored as plain tables"] if count else []


def load_source(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | None = None,
    given: GivenUnit | None = None,
    swap: bool = False,
    as_on: date | None = None,
) -> Loaded:
    """Load one diligence source file of `kind` (a bank statement through `fin.diligence.bank`),
    or a file as plain tables (`fin.plain.load`, the kind `table`, or a source file no column
    profile reads; `swap`: --swap-dates; `as_on`: --as-on); a company database this
    call made is removed again when nothing loaded."""
    created = ensure_company_db(run.root, company)
    config = load_config(run.root)
    try:
        if kind == TABLE:
            return load_table(run, company, path)
        if kind == "bank":
            loaded = ingest_bank(run, config, company, path, profile, swap=swap)
        else:
            loaded = or_table(
                run,
                (company, path, kind),
                lambda: ingest_source(
                    run, config, company, path, kind, profile, given=given, swap=swap, as_on=as_on
                ),
            )
        return replace(loaded, lines=[*loaded.lines, *_rest(run, company, path)])
    finally:
        if created:
            discard_if_empty(run.root, company)

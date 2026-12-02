"""Loading one file as the kind the user states (docs/product.md, SPEC-03, SPEC-23 rows 1 and 7):
`fin ingest <co> <file> --kind <kind>` calls `load_source`, which
also loads statements with a reading (`fin ingest --reading`) and operating figures from
their reading (`fin figures load`, `fin.figures.load`). fin never guesses the kind: the user or
the assistant names it. A reading is a CSV in review/<company>/, where the assistant writes one and
where an uploaded .csv goes."""

from pathlib import Path

from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.loading import Loaded
from fin.diligence.sources import ingest_source
from fin.ingest import GivenUnit
from fin.paths import review_dir
from fin.services.ingest import discard_if_empty, ensure_company_db

STATEMENTS = "statements"
FIGURES = "operating_figures"


def load_source(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | None = None,
    given: GivenUnit | None = None,
) -> Loaded:
    """Load one diligence source file of `kind` (a bank statement through `fin.diligence.bank`);
    a company database this call made is removed again when nothing loaded."""
    created = ensure_company_db(run.root, company)
    config = load_config(run.root)
    try:
        if kind == "bank":
            return ingest_bank(run, config, company, path, profile)
        return ingest_source(run, config, company, path, kind, profile, given=given)
    finally:
        if created:
            discard_if_empty(run.root, company)


def readings(root: Path, company: str) -> list[str]:
    """The reading CSVs in review/<company>/, by name: what Load as offers to read a file with."""
    folder = review_dir(root, company)
    return sorted(p.name for p in folder.glob("*.csv") if p.is_file()) if folder.is_dir() else []

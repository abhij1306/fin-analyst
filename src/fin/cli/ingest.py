"""`fin ingest`, `fin ingest-batch` and `fin verify`."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.errors import FileUnreadable
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company, echo_refresh
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.profiles import KINDS
from fin.ingest import UNIT_ANSWERS, GivenUnit, files_in
from fin.metrics.export import refresh_analytics
from fin.output.as_json import json_option
from fin.paths import COMPANY_NAME, inbox_dir
from fin.services.ingest import check, discard_if_empty, ensure_company_db, ingest_files
from fin.services.profiles import format_preview
from fin.verify import format_result, verify

ForceOption = Annotated[
    bool,
    typer.Option("--force", help="Load files already ingested again, as a new version."),
]


JsonOption = Annotated[bool, json_option("Print one JSON object: one entry per file.")]


def _ingest_files(
    run: Run,
    batch: list[tuple[str, list[Path]]],
    force: bool,
    reading: Path | None = None,
    unit: GivenUnit | None = None,
) -> None:
    """Ingest each company's files, printing progress as `[i/N] company/file: outcome`; in JSON
    mode one object at the end, with one entry per file and the analytics refresh."""
    companies = [company for company, _ in batch]
    if not run.as_json:
        ingest_files(run, batch, force, reading, unit, told=typer.echo)
        echo_refresh(run, companies)
        return
    kept: list[dict[str, Any]] = []
    ingest_files(run, batch, force, reading, unit, kept=kept)
    refresh = refresh_analytics(run, companies)
    done = {"companies": refresh.companies, "metric_rows": refresh.metric_rows}
    typer.echo(json.dumps({"files": kept, "refreshed": done, "run_id": run.run_id}, default=str))


def _load_source(
    run: Run, company: str, path: Path, kind: str, profile: str | None, given: GivenUnit | None
) -> None:
    """`fin ingest --kind`: load one diligence source file and say what it loaded as."""
    created = ensure_company_db(run.root, company)
    config = load_config(run.root)
    try:
        if kind == "bank":
            loaded = ingest_bank(run, config, company, path, profile)
        else:
            loaded = ingest_source(run, config, company, path, kind, profile, given=given)
    finally:
        if created:
            discard_if_empty(run.root, company)
    if not run.as_json:
        typer.echo(f"{company}/{path.name}: " + "\n  ".join(loaded.lines))
        return
    data = {"company": company, "file": path.name, "outcome": "loaded", "kind": kind}
    data |= {"file_id": loaded.file_id, "period": loaded.period, "profile": loaded.profile}
    data |= {"profile_sha256": loaded.profile_sha256, "lines": loaded.lines, "next": None}
    typer.echo(json.dumps({"files": [data], "run_id": run.run_id}, default=str))


def _check(
    run: Run,
    company: str,
    path: Path,
    kind: str | None,
    profile: str | None,
    given: GivenUnit | None,
) -> None:
    """`fin ingest --check`: what the file would load as; nothing is loaded."""
    found = check(run, company, path, kind, profile, given)
    if run.as_json:
        typer.echo(json.dumps(found, default=str))
        return
    if kind is not None:
        lines = format_preview(found)
    else:
        loaded = found["loaded_as"]
        lines = [
            f"{company}/{path.name}: statements {', '.join(found['statements']) or 'none'}",
            f"periods: {', '.join(found['periods']) or 'none'}",
            f"units: {', '.join(found['units']) or 'none'}",
            f"facts: {found['facts']}; not read: {len(found['not_read'])}",
            *([f"already loaded as doc_id {loaded} (E105)"] if loaded is not None else []),
        ]
    typer.echo("\n".join([*lines, "nothing loaded (--check)", f"next: {found['next']}"]))


def _check_usage(
    path: Path | None,
    force: bool,
    reading: Path | None,
    kind: str | None,
    profile: str | None,
    unit: str | None = None,
    checking: bool = False,
) -> None:
    """Usage errors, before the run starts (like the option callbacks)."""
    one_file = path is not None and path.is_file()
    if checking and (not one_file or force or reading is not None):
        raise typer.BadParameter("--check needs PATH to be one file, without --force or --reading")
    if reading is not None and not one_file:
        raise typer.BadParameter("--reading needs PATH to be the one file it was read from")
    if unit is not None and not one_file:
        raise typer.BadParameter("--unit needs PATH to be the one file whose unit it answers")
    if kind == "bank" and unit is not None:
        raise typer.BadParameter(
            "--kind bank does not take --unit: a statement is in its own currency"
        )
    if kind is not None:
        _check_kind(kind, one_file, force or reading is not None)
    elif profile is not None:
        raise typer.BadParameter("--profile needs --kind")


def _check_kind(kind: str, one_file: bool, other_mode: bool) -> None:
    """Usage errors of `--kind`: `other_mode` is whether --force or --reading was given."""
    if kind not in KINDS or not one_file:
        raise typer.BadParameter(f"--kind takes {' or '.join(KINDS)} and PATH as one file")
    if other_mode:
        raise typer.BadParameter("--kind does not take --force or --reading")


def _unit_answer(value: str | None) -> str | None:
    if value is not None and value not in UNIT_ANSWERS:
        raise typer.BadParameter(f"use one of: {', '.join(UNIT_ANSWERS)}")
    return value


@app.command()
def ingest(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    path: Annotated[
        Path | None,
        typer.Argument(help="A file or folder. Default: inbox/<company>/ in the data folder."),
    ] = None,
    force: ForceOption = False,
    reading: Annotated[
        Path | None,
        typer.Option(
            "--reading",
            help="A reading file (CSV of figures Claude read from PATH's pages or cells): loaded "
            "for the statements fin cannot read. PATH must be one file.",
        ),
    ] = None,
    kind: Annotated[
        str | None,
        typer.Option(
            "--kind",
            help=f"Load PATH as a diligence source file: {' or '.join(KINDS)} (needs an open "
            "engagement; the period comes from the export's header).",
        ),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            help="With --kind: the column profile by name (fin profile list). Default: of the "
            "confirmed and shipped profiles of the kind, the one that fits the headers best.",
        ),
    ] = None,
    unit: Annotated[
        str | None,
        typer.Option(
            "--unit",
            callback=_unit_answer,
            help="The user's answer to 'which unit?' for a file whose statements name none: "
            f"{', '.join(UNIT_ANSWERS)}. Used only where no unit line is found; stored as given "
            "by the user. PATH must be one file.",
        ),
    ] = None,
    check_only: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Say what PATH would load as (kind, profile, period, unit, the preview) and "
            "whether it can load now; load nothing.",
        ),
    ] = False,
    json_output: JsonOption = False,
) -> None:
    """Load Excel and PDF documents for one company. Files already loaded are skipped (E105).
    With --kind, load one diligence source file (trial balance, Ledger Vouchers, registers, bank
    statement, payroll, orderbook, GST return, fixed-asset register) instead; --unit answers
    "which unit?" for one whose export prints none."""

    _check_usage(path, force, reading, kind, profile, unit, check_only)
    given = GivenUnit(UNIT_ANSWERS[unit], from_environment()) if unit is not None else None

    def body(run: Run) -> None:
        if check_only and path is not None:
            _check(run, company, path, kind, profile, given)
        elif kind is not None and path is not None:
            _load_source(run, company, path, kind, profile, given)
        else:
            source = path if path is not None else inbox_dir(run.root, company)
            _ingest_files(run, [(company, files_in(source))], force, reading, given)

    args = {"company": company, "path": path, "force": force, "reading": reading}
    args |= {"kind": kind, "profile": profile, "unit": unit, "check": check_only}
    execute("ingest", args | {"json": json_output}, body)


@app.command("ingest-batch")
def ingest_batch(
    folder: Annotated[
        Path | None,
        typer.Argument(help="A folder with one sub-folder per company. Default: inbox/."),
    ] = None,
    force: ForceOption = False,
    json_output: JsonOption = False,
) -> None:
    """Load every company sub-folder of FOLDER. Safe to re-run after an interruption: files
    already loaded are skipped (E105), so it resumes where it stopped."""

    def body(run: Run) -> None:
        source = folder if folder is not None else run.root / "inbox"
        if not source.is_dir():
            raise FileUnreadable(f"{source} is not a folder")
        jobs: list[tuple[str, list[Path]]] = []
        for entry in sorted(source.iterdir()):
            if entry.is_dir() and COMPANY_NAME.match(entry.name):
                jobs.append((entry.name, files_in(entry)))
            elif not entry.name.startswith("."):
                run.skipped += 1
                message = (
                    f"{entry.name}: skipped; put files in a company folder named with lower-case "
                    "letters, digits, '-' and '_'"
                )
                run.event("ingest", message, level="warning", file=entry.name)
                if not run.as_json:
                    typer.echo(message)
        _ingest_files(run, jobs, force)

    execute("ingest-batch", {"folder": folder, "force": force, "json": json_output}, body)


@app.command("verify")
def verify_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    path: Annotated[Path, typer.Argument(help="The original document the reading was read from.")],
    reading: Annotated[
        Path, typer.Option("--reading", help="An independent reading of the document (CSV).")
    ],
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
) -> None:
    """Compare a Claude reading of a document with what is loaded for it: agree, differ,
    missing in fin, missing in reading. Run it on any loaded or held document, any number of times;
    each run and its lines are recorded (verify_runs, verify_lines). Lines that do not agree are
    findings (shown, and recorded in the audit log), not errors. No figure is changed."""

    def body(run: Run) -> None:
        result = verify(run, company, path, reading)
        if json_output:
            refresh_analytics(run, [company])
            typer.echo(json.dumps(result, indent=2, default=str))
        else:
            typer.echo(format_result(result))
            echo_refresh(run, [company])

    execute(
        "verify",
        {"company": company, "path": path, "reading": reading, "json": json_output},
        body,
    )

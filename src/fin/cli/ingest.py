"""`fin ingest` and `fin verify`."""

import json
from datetime import date, datetime
from pathlib import Path
from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.extract.date_swap import FIELDS as SWAPPED_KINDS
from fin.extract.profiles import KINDS
from fin.ingest import UNIT_ANSWERS, GivenUnit, Outcome
from fin.ingest_read import EXCEL_SUFFIXES
from fin.intake.kinds import ARCHIVE_SUFFIXES
from fin.intake.report import DATABOOK, as_data, format_report
from fin.output.as_json import echo, json_option
from fin.plain.load import TABLE, format_plan
from fin.services.ingest import check, files_json, ingest_statements, outcome_object
from fin.services.intake import folders, in_unit, missing, named_kind, take_file, take_in
from fin.services.loading import STATEMENTS, load_source
from fin.services.profiles import format_preview
from fin.verify import format_result, verify

DATED_KINDS = tuple(kind for kind in KINDS if kind not in ("registers", "bank"))
JsonOption = Annotated[bool, json_option("Print one JSON object: one entry per file.")]


def _take_in(
    run: Run,
    company: str,
    path: Path | None,
    force: bool,
    check_only: bool,
    unit: GivenUnit | None = None,
) -> None:
    """Load what is new in a folder (without a path: the company's folders), or with `unit` the
    files held for want of one, and print the summary."""
    if unit is not None:
        reports = [in_unit(run, company, unit)]
    else:
        given = [path] if path is not None else folders(run.root, company)
        reports = [take_in(run, company, p, force=force, check=check_only) for p in given]
    gone = missing(run.root, company) if path is None and unit is None else []
    if run.as_json:
        data = {"folders": [as_data(r) for r in reports], "run_id": run.run_id}
        data |= {"missing_folders": gone} if gone else {}
        typer.echo(json.dumps(data, default=str))
        return
    lines = [line for r in reports for line in format_report(r)]
    lines += [f"not looked at, the folder is not there now: {folder}" for folder in gone]
    typer.echo("\n".join(lines))


def _one(run: Run, company: str, path: Path, outcome: Outcome, lines: tuple[str, ...] = ()) -> None:
    """Print what one file loaded as."""
    if run.as_json:
        data = outcome_object(company, path, outcome) | ({"lines": list(lines)} if lines else {})
        typer.echo(files_json([data], run.run_id))
        return
    typer.echo(f"{company}/{path.name}: " + "\n  ".join((outcome.text, *lines)))


def _load_source(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | None,
    given: GivenUnit | None,
    swap: bool,
    as_on: date | None,
) -> None:
    """`fin ingest --kind`: load one diligence source file and say what it loaded as."""
    loaded = load_source(run, company, path, kind, profile, given, swap, as_on)
    if not run.as_json:
        typer.echo(f"{company}/{path.name}: " + "\n  ".join(loaded.lines))
        return
    outcome = "held" if loaded.held else "loaded"
    data = {"company": company, "file": path.name, "outcome": outcome, "kind": kind}
    data |= {"file_id": loaded.file_id, "period": loaded.period, "profile": loaded.profile}
    data |= {"profile_sha256": loaded.profile_sha256, "lines": loaded.lines, "next": None}
    typer.echo(files_json([data], run.run_id))


def _check(
    run: Run,
    company: str,
    path: Path,
    kind: str | None,
    profile: str | None,
    given: GivenUnit | None,
    sheets: tuple[str, ...],
    swap: bool,
    as_on: date | None,
) -> None:
    """`fin ingest --check`: what the file would load as; nothing is loaded."""
    if kind is None and given is None and not sheets:
        kind, profile = named_kind(run, company, path)
    if kind == DATABOOK:
        _take_in(run, company, path, False, True)
        return
    found = check(run, company, path, kind, profile, given, sheets, swap, as_on)
    if run.as_json:
        entry = {"company": company, "file": path.name, "outcome": "checked"} | found
        typer.echo(files_json([entry], run.run_id))
        return
    if kind == TABLE:
        lines = format_plan(path, found["tables"])
    elif kind not in (None, STATEMENTS):
        lines = format_preview(found)
    else:
        loaded = found["loaded_as"]
        lines = [
            f"{company}/{path.name}: statements {', '.join(found['statements']) or 'none'}",
            f"periods: {', '.join(found['periods']) or 'none'}",
            f"units: {', '.join(found['units']) or 'none'}",
            f"facts: {found['facts']}; not read: {len(found['not_read'])}",
            f"sheets not read as statements: {', '.join(found['skipped_sheets']) or 'none'}",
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
    if checking and (force or reading is not None):
        raise typer.BadParameter("--check does not take --force or --reading")
    if reading is not None and not one_file:
        raise typer.BadParameter("--reading needs PATH to be the one file it was read from")
    if unit is not None and not one_file and (path is not None or force or checking):
        raise typer.BadParameter(
            "--unit needs PATH to be the one file whose unit it answers, or only the company: "
            "every file held for want of a unit"
        )
    if kind == "bank" and unit is not None:
        raise typer.BadParameter(
            "--kind bank does not take --unit: a statement is in its own currency"
        )
    if kind == TABLE and (unit is not None or profile is not None):
        raise typer.BadParameter(
            "--kind table takes neither --unit nor --profile: the file is stored as it is"
        )
    if kind is not None and kind != STATEMENTS:
        _check_kind(kind, one_file, force or reading is not None)
    elif profile is not None:
        raise typer.BadParameter("--profile needs --kind of a source file")
    elif kind is not None and not one_file:
        raise typer.BadParameter("--kind needs PATH to be one file")


def _check_kind(kind: str, one_file: bool, other_mode: bool) -> None:
    """Usage errors of `--kind`: `other_mode` is whether --force or --reading was given."""
    if kind not in (*KINDS, TABLE) or not one_file:
        raise typer.BadParameter(
            f"--kind takes {' or '.join((*KINDS, STATEMENTS, TABLE))} and PATH as one file"
        )
    if other_mode:
        raise typer.BadParameter("--kind does not take --force or --reading")


def _sheet_names(sheets: str | None, path: Path | None, kind: str | None) -> tuple[str, ...]:
    """The names `--sheets` gives; a usage error when it is not for one workbook's statements."""
    if sheets is None:
        return ()
    if path is None or path.suffix.lower() not in EXCEL_SUFFIXES or not path.is_file():
        raise typer.BadParameter("--sheets needs PATH to be the one workbook it names sheets of")
    if kind not in (None, STATEMENTS):
        raise typer.BadParameter("--sheets reads statements only")
    names = tuple(name.strip() for name in sheets.split(",") if name.strip())
    if not names:
        raise typer.BadParameter("--sheets names no sheet")
    return names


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
        typer.Argument(
            help="A folder, taken with its sub-folders, or one file. Default: the folders given "
            "before and inbox/<company>/ in the data folder."
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Load statements already loaded again, as a new version."),
    ] = False,
    reading: Annotated[
        Path | None,
        typer.Option(
            "--reading",
            help="A reading file (CSV of figures Claude read from PATH's pages or cells): loaded "
            "for the statements fin cannot read, or with --force in place of fin's own lines for "
            "every statement it gives. PATH must be one file.",
        ),
    ] = None,
    kind: Annotated[
        str | None,
        typer.Option(
            "--kind",
            help="What PATH is, when fin does not recognise it or takes it for something else: "
            f"{' or '.join(KINDS)} (a source file: needs an open engagement), statements (the "
            "company's own accounts), or table (stored as it is and read with fin sql).",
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
            help="The unit, from the user, for a file whose statements name none (without it they "
            f"load as printed, held by a finding): {', '.join(UNIT_ANSWERS)}. Used only where no "
            "unit line is found (with --kind, over the profile's unit; a held copy of the same "
            "file loads again); stored as given by the user. PATH is one file; without PATH, every "
            "source file held for want of a unit.",
        ),
    ] = None,
    sheets: Annotated[
        str | None,
        typer.Option(
            "--sheets",
            help="Read only these sheets of a workbook, as `name,name`: one company or version of "
            "a file that holds several. PATH must be one workbook.",
        ),
    ] = None,
    check_only: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Say what PATH would load as and whether it can load now (one file: with its "
            "profile, period, unit and a preview); load nothing.",
        ),
    ] = False,
    swap_dates: Annotated[
        bool,
        typer.Option(
            "--swap-dates",
            help="With --kind registers, ledger_vouchers, bank or gst: the user says the file's "
            "real dates have day and month swapped (finding dates_swapped); swap them back. A "
            "held copy of the same file loads again.",
        ),
    ] = False,
    as_on: Annotated[
        datetime | None,
        typer.Option(
            "--as-on",
            formats=["%Y-%m-%d"],
            help="With --kind of a source file that states no date or period (a payroll list, a "
            "register): the date it is as on, from the user; the last day of the period it covers.",
        ),
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """Load a company's files: give the folder they are in. fin recognises each file by its content
    (statements, trial balance, Ledger Vouchers, registers, bank statement, payroll, orderbook, GST
    return, fixed-asset register, stock summary, a third party's databook), loads what is new or
    changed since the last run, and says what is held, needs a decision or cannot be loaded."""

    _check_usage(path, force, reading, kind, profile, unit, check_only)
    named = _sheet_names(sheets, path, kind)
    if swap_dates and kind not in SWAPPED_KINDS:
        raise typer.BadParameter(f"--swap-dates needs --kind {' or '.join(SWAPPED_KINDS)}")
    if as_on is not None and kind not in DATED_KINDS:
        raise typer.BadParameter(f"--as-on needs --kind {' or '.join(DATED_KINDS)}")
    day = as_on.date() if as_on is not None else None
    given = GivenUnit(UNIT_ANSWERS[unit], from_environment()) if unit is not None else None

    def body(run: Run) -> None:
        if path is None or not path.is_file() or path.suffix.lower() in ARCHIVE_SUFFIXES:
            _take_in(run, company, path, force, check_only, given)
        elif check_only:
            _check(run, company, path, kind, profile, given, named, swap_dates, day)
        elif kind is not None and kind != STATEMENTS:
            _load_source(run, company, path, kind, profile, given, swap_dates, day)
        elif kind or force or reading or given or named:
            _one(run, company, path, ingest_statements(
                run, company, path, force, reading, given, named
            ))  # fmt: skip
        else:
            done = take_file(run, company, path)
            _one(run, company, path, done.outcome, done.lines)

    args = {"company": company, "path": path, "force": force, "reading": reading}
    args |= {"kind": kind, "profile": profile, "unit": unit, "check": check_only}
    args |= {"sheets": sheets, "swap_dates": swap_dates, "as_on": day}
    execute("ingest", args | {"json": json_output}, body)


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
        echo(result, format_result(result), json_output)

    execute(
        "verify",
        {"company": company, "path": path, "reading": reading, "json": json_output},
        body,
    )

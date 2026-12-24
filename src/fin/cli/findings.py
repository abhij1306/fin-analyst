"""`fin findings` and `fin status`."""

from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company, check_optional_company
from fin.findings import list_findings
from fin.findings_grouped import format_row, grouped, of_kind
from fin.ids import parse, spelled
from fin.output.as_json import echo, json_option
from fin.output.listed import FullOption, echo_rows
from fin.paths import data_dir
from fin.services import decisions
from fin.services.result import show
from fin.services.state import brief, format_state, state
from fin.status import companies

findings_app = typer.Typer(
    no_args_is_help=True,
    help="Findings: figures in what a company filed that do not add up. Show them; save as is.",
)
app.add_typer(findings_app, name="findings")


FileOption = Annotated[
    str | None, typer.Option("--file", help="Only the findings on this file, by its name.")
]
KindOption = Annotated[
    str | None, typer.Option("--kind", help="Only this kind, as the list names it.")
]


@findings_app.command("list")
def findings_list(
    company: Annotated[
        str | None, typer.Argument(callback=check_optional_company, help="Only this company.")
    ] = None,
    file: FileOption = None,
    kind: KindOption = None,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
    full: FullOption = False,
) -> None:
    """Open findings, then accepted ones: this document's figure and what it was compared with,
    each with its file and page or cell. Many of one kind on one file are one line with their count
    and the first of them; --file and --kind list each, and like --full every line of a difference
    between two documents. A document with open findings is held, not in current
    figures and metrics, but for a difference with another document (E404), which only informs."""

    def body(run: Run) -> None:
        names = [company] if company is not None else companies(run.root)
        rows = [row for name in names for row in list_findings(run, name)]
        rows = of_kind(rows, file, kind) if file or kind or full else grouped(rows)
        if not (full or file or kind or json_output):
            rows = [{k: v for k, v in row.items() if k != "lines"} for row in rows]
        if json_output:
            rows = [r | {"ids": spelled(r["ids"])} if "ids" in r else r for r in rows]
        listed: set[str] = set()
        echo_rows(rows, json_output, lambda row: format_row(row, listed), "no findings", full)

    args = {"company": company, "file": file, "kind": kind, "json": json_output}
    execute("findings list", args, body)


@findings_app.command("accept")
def findings_accept(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    ids: Annotated[
        list[str] | None,
        typer.Argument(help="Finding ids from `fin findings list` (3 7 10-40)."),
    ] = None,
    file: FileOption = None,
    kind: KindOption = None,
) -> None:
    """Save as is: accept open findings, by id or every one of a kind on a file (--file and
    --kind). A held document with no open findings left is loaded
    exactly as filed; its findings stay attached, marked accepted."""

    if bool(ids) == bool(file and kind) or bool(file) != bool(kind):
        raise typer.BadParameter("give the finding ids, or --file and --kind together")
    of = (file, kind) if file and kind else None
    given, actor = parse(ids or []), from_environment()
    show(decisions.accept_findings(data_dir(), company, given, via="cli", actor=actor, of=of))


@app.command("status")
def status_command(
    company: Annotated[
        str | None, typer.Argument(callback=check_optional_company, help="Only this company.")
    ] = None,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
    full: FullOption = False,
) -> None:
    """The state of each company, with or without an engagement: periods loaded and gaps, held
    documents, open and accepted findings, figures read by Claude or the PDF add-on, inbox files
    not yet ingested, what waits for the user; an open engagement's queries, proposed adjustments,
    gates and plan (each reconciliation, the recast and each forensic test: applies, cannot run,
    ran or stale); and everything stored that applies to it (playbook entries and rules, saved
    metrics and checks, measures, column profiles, templates) with its status. --full adds each
    check that did not run, a line per reconciliation and test, and the rules at fin's default. Runs
    nothing."""

    def body(run: Run) -> None:
        result = state(run, company)
        echo(result if full else brief(result), format_state(result, full), json_output)

    execute("status", {"company": company, "json": json_output}, body)

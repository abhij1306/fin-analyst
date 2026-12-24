"""`fin findings` and `fin status`."""

from functools import partial
from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company, check_optional_company
from fin.findings import format_finding, list_findings
from fin.findings_grouped import format_open, grouped, of_kind
from fin.ids import parse, spelled
from fin.output.as_json import echo, json_option
from fin.output.listed import FullOption, brief, echo_rows
from fin.paths import data_dir
from fin.services import decisions
from fin.services.result import show
from fin.services.state import brief as brief_state
from fin.services.state import format_state, state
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
    """Open findings by file: this document's figure and what it was compared with, each with its
    page or cell; the accepted ones are counted by kind. Many of one kind on one file are one line
    with their count and first ids; --file, --kind or --full list each, with every line of a
    difference between two documents. A document with open findings is held, not in current
    figures and metrics, but for a difference with another document (E404), which only informs."""

    def body(run: Run) -> None:
        names = [company] if company is not None else companies(run.root)
        rows = [row for name in names for row in list_findings(run, name)]
        each = bool(full or file or kind)
        rows = of_kind(rows, file, kind) if each else grouped(rows)
        if json_output:
            rows = [r | {"ids": spelled(r["ids"])} if "ids" in r else r for r in rows]
        if each or json_output:
            listed: set[str] = set()
            line = partial(format_finding, listed=listed)
            echo_rows(rows, json_output, line, "no findings", full)
            return
        short = [{k: v for k, v in row.items() if k != "lines"} for row in rows]
        lines = brief(format_open(short), "`--full` prints every one") or ["no findings"]
        if any(row["status"] == "open" for row in rows):
            lines.append("to save as is: `fin findings accept <company> <ids>` (3 7 10-40)")
        typer.echo("\n".join(lines))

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
    """Save as is: accept open findings, by id or every one of a file (--file), a kind (--kind) or
    both. A held document with no open findings left is loaded exactly as filed; its findings stay
    attached, marked accepted."""

    if bool(ids) == bool(file or kind):
        raise typer.BadParameter("give the finding ids, or --file, --kind or both")
    of = (file, kind) if file or kind else None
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
        echo(result if full else brief_state(result), format_state(result, full), json_output)

    execute("status", {"company": company, "json": json_output}, body)

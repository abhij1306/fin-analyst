"""`fin discrepancies <company> [--name] [--level] [--over-threshold] [--json]`: every
difference of the latest reconciliations in one list, ranked by amount, in the display unit
(`fin.discrepancies`), or counted by kind when the list is long.
Read-only: a difference is queried (`fin query raise --items`), never fixed."""

from typing import Annotated

import typer

from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.discrepancies.rows import discrepancy_rows, format_rows, format_summary, long, summary
from fin.discrepancies.view import LEVELS
from fin.output.as_json import json_option, print_json
from fin.output.listed import FullOption, echo_rows, slim
from fin.reconcile import CHECK_PREFIX, NAMES

REFERENCE = "reference_comparison"


def _level(value: str | None) -> str | None:
    if value is not None and value not in LEVELS:
        raise typer.BadParameter(f"use one of: {', '.join(LEVELS)}")
    return value


def _name(value: str | None) -> str | None:
    if value is None or value in (*NAMES, REFERENCE) or value.startswith(CHECK_PREFIX):
        return value
    raise typer.BadParameter(f"use one of: {', '.join((*NAMES, REFERENCE))}, or check:<name>")


@app.command("discrepancies")
def discrepancies(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    level: Annotated[
        str | None,
        typer.Option(
            "--level", callback=_level, help="Only this level: " + ", ".join(LEVELS) + "."
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option("--name", callback=_name, help="Only this reconciliation, e.g. sales_cutoff."),
    ] = None,
    over: Annotated[
        bool, typer.Option("--over-threshold", help="Only differences at or above the threshold.")
    ] = False,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
    full: FullOption = False,
) -> None:
    """Every difference of the latest reconciliations of the open engagement, from the headline
    (trial balance against statements, reference figures that differ, and the recast's
    recognition difference against the books) through accounts and parties to invoices and bank
    lines, each under its parent with what its children explain and what is left unexplained,
    and the other reconciliations' lines as roots beside them. Ranked by amount, in the display
    unit. Rows that can be queried go to `fin query raise --items` (reference rows to
    `fin reference query`). A list too long for a chat is counted per reconciliation, period,
    level and kind first; an option lists the rows."""

    def body(run: Run) -> None:
        result = discrepancy_rows(run.root, company, level, over, name=name)
        if not (level or over or name or full) and long(result):
            if json_output:
                rows = result["rows"]
                return print_json({"row_count": len(rows), "summary": summary(rows)})
            return typer.echo(format_summary(company, result))
        if json_output:
            return echo_rows(slim(result["rows"]), True, str, "", full)
        typer.echo(format_rows(company, result, full))

    execute("discrepancies", {"company": company, "level": level, "over": over, "name": name}, body)

"""`fin period list`: the company's financial years as defined (fin.periods)."""

from typing import Annotated

import typer

from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.output.as_json import echo, json_option
from fin.periods import format_years, years

period_app = typer.Typer(
    no_args_is_help=True,
    help="The company's financial years: those its documents define (a long first year, a change "
    "of year end) and the twelve-month years around them.",
)
app.add_typer(period_app, name="period")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]


@period_app.command("list")
def period_list(
    company: Company, json_output: Annotated[bool, json_option("Print JSON.")] = False
) -> None:
    """The years from the first defined one, or the configured start, to the year after the latest
    figure: dates, months, the comparable prior year and the document that defined it."""

    def body(run: Run) -> None:
        rows = years(run.root, company)
        echo(rows, format_years(company, rows), json_output)

    execute("period list", {"company": company}, body)

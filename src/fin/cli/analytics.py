"""`fin analytics <company>`: every analysis table the registry marks for it
(`fin.diligence.analysis_tables`), from the registers (`fin.diligence.analytics`)."""

from typing import Annotated

import typer

from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.config import load_config
from fin.diligence import analytics
from fin.output.as_json import json_option, print_json
from fin.output.listed import FullOption


@app.command("analytics")
def analytics_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    tables: Annotated[
        list[str] | None, typer.Argument(help="Only these tables, by the names the list shows.")
    ] = None,
    json_output: Annotated[bool, json_option("Print the views as JSON.")] = False,
    full: FullOption = False,
) -> None:
    """The latest engagement's analysis tables, from the registry (fin.diligence.analysis_tables):
    customer, product, sector and retention tables, the named margins, the half-years and the stub,
    and the fixed-asset tables, then the period-end revenue. Each names its basis and its rules with
    their value and source; a figure not confirmed carries its evidence class; missing is n/a;
    customers are tokens. Without TABLES the list of tables with their row counts and the period-end
    revenue; with them their rows (the first that fit); --full prints every row, of every table when
    none is named."""

    def body(run: Run) -> None:
        display = None if json_output else load_config(run.root).display_for(company)
        data = analytics.collect(run, company, tables, display)
        if not full:
            data = analytics.brief_tables(data) if tables else analytics.listed(data)
        if display is None:
            print_json(data)
        else:
            typer.echo(analytics.format_report(company, data, display))

    execute("analytics", {"company": company, "tables": tables, "json": json_output}, body)

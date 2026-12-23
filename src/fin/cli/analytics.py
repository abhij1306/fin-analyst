"""`fin analytics <company>`: every analysis table the registry marks for it
(`fin.diligence.analysis_tables`), from the registers (`fin.diligence.analytics`)."""

from typing import Annotated

import typer

from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.config import load_config
from fin.diligence import analytics
from fin.output.as_json import json_option, print_json


@app.command("analytics")
def analytics_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    json_output: Annotated[bool, json_option("Print the views as JSON.")] = False,
) -> None:
    """The latest engagement's analysis tables, from the registry (fin.diligence.analysis_tables):
    customer, product, sector and retention tables, the named margins, the half-years and the stub,
    and the fixed-asset tables, then the period-end revenue. Each names its basis and its rules with
    their value and source; a figure not confirmed carries its evidence class; missing is n/a;
    customers are tokens."""

    def body(run: Run) -> None:
        if json_output:
            print_json(analytics.collect(run, company))
            return
        display = load_config(run.root).display_for(company)
        data = analytics.collect(run, company, display)
        typer.echo(analytics.format_report(company, data, display))

    execute("analytics", {"company": company, "json": json_output}, body)

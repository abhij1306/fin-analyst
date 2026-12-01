"""`fin requests list|set|export` (SPEC-22 item 14): the information request list against what the
open engagement has loaded. The logic is in `fin.diligence.requests`; set and export run through
`fin.services.requests`, which the Engagement screen calls too."""

import json
from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.diligence import requests
from fin.output.as_json import json_option
from fin.paths import data_dir
from fin.services import requests as service
from fin.services.result import show

requests_app = typer.Typer(
    no_args_is_help=True,
    help="The information request list: what is loaded, partly loaded or missing.",
)
app.add_typer(requests_app, name="requests")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]


@requests_app.command("list")
def list_command(
    company: Company,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
) -> None:
    """Each item of the list: loaded, partly (the periods missing) or missing, its files and due
    date. The list is templates/data_pack.toml in the data folder once the user confirmed it (fin
    template), else fin's."""

    def body(run: Run) -> None:
        result = requests.request_list(run, company)
        if json_output:
            typer.echo(json.dumps(result, indent=2, default=str))
            return
        typer.echo(requests.format_list(result))

    execute("requests list", {"company": company, "json": json_output}, body)


@requests_app.command("set")
def set_command(
    company: Company,
    item: Annotated[str, typer.Argument(help="The item's name, as fin requests list shows it.")],
    due: Annotated[str, typer.Option("--due", help="The due date the user set, YYYY-MM-DD.")],
) -> None:
    """Record the due date the user set for one item."""
    show(service.set_due(data_dir(), company, item, due, via="cli", actor=from_environment()))


@requests_app.command("export")
def export_command(company: Company) -> None:
    """Write the list to exports/<company>/<run_id>/requests.xlsx for the user to send. fin sends
    nothing."""
    show(service.export_requests(data_dir(), company, via="cli", actor=from_environment()))

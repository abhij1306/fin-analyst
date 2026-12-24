"""`fin requests list|set|not-available|export` (SPEC-22 item 14): the information request list
against what the open engagement has loaded. The logic is in `fin.diligence.requests` and
`fin.diligence.unavailable`; the changes and export run through `fin.services.requests`."""

from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.diligence import requests
from fin.output.as_json import json_option, print_json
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
    """Each item of the list: loaded, partly (the periods missing), received or missing, its files
    and due date. The list is templates/data_pack.toml in the data folder once the user confirmed it
    (fin template), else fin's."""

    def body(run: Run) -> None:
        result = requests.request_list(run, company)
        if json_output:
            print_json(result)
            return
        typer.echo(requests.format_list(result))

    execute("requests list", {"company": company, "json": json_output}, body)


@requests_app.command("set")
def set_command(
    company: Company,
    item: Annotated[str, typer.Argument(help="The item's name, as fin requests list shows it.")],
    due: Annotated[
        str | None, typer.Option("--due", help="The due date the user set, YYYY-MM-DD.")
    ] = None,
    received: Annotated[
        bool | None,
        typer.Option(
            "--received/--not-received",
            help="An item of kind other (a document fin does not load): whether the user has it.",
        ),
    ] = None,
) -> None:
    """Record the due date the user set for one item, or that the user received a document fin does
    not load."""
    if due is None and received is None:
        raise typer.BadParameter("give --due, --received or --not-received")
    actor = from_environment()
    show(service.set_item(data_dir(), company, item, due, received, via="cli", actor=actor))


@requests_app.command("not-available")
def not_available_command(
    company: Company,
    kind: Annotated[str, typer.Argument(help="trial_balance or ledger_vouchers.")],
    period: Annotated[str, typer.Argument(help="A period of the engagement, e.g. FY24.")],
    words: Annotated[
        str | None, typer.Option("--words", help="Why there is no such file, in the user's words.")
    ] = None,
    withdraw: Annotated[bool, typer.Option("--withdraw", help="Take the record back.")] = False,
) -> None:
    """Record that the company has no such file, only when the user says so: gate G1 then passes it
    and shows the words. A file loaded later takes its place."""
    if (words is None) != withdraw:
        raise typer.BadParameter("give --words or --withdraw, one of them")
    actor = from_environment()
    show(
        service.set_not_available(data_dir(), company, kind, period, words, via="cli", actor=actor)
    )


@requests_app.command("export")
def export_command(company: Company) -> None:
    """Write the list to exports/<company>/<run_id>/requests.xlsx for the user to send. fin sends
    nothing."""
    show(service.export_requests(data_dir(), company, via="cli", actor=from_environment()))

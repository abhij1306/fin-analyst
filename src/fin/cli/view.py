"""`fin view link|sync|apply` (docs/ui.md): the deal page, one Claude artifact per company at one
link. fin writes the page's files; Claude publishes the changed ones and reads the presses back."""

from typing import Annotated

import typer

from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.output.as_json import echo, json_option
from fin.paths import data_dir
from fin.services.result import show
from fin.view import actions, sync

view_app = typer.Typer(
    no_args_is_help=True,
    help="The deal page (a Claude artifact): record its link, write its files, take its presses.",
)
app.add_typer(view_app, name="view")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]


@view_app.command("link")
def link_command(
    company: Company,
    url: Annotated[str, typer.Argument(help="The artifact's claude.ai link.")],
) -> None:
    """Record the artifact the company's deal page is published to."""

    def body(run: Run) -> None:
        sync.set_link(run.root, company, url)
        typer.echo(f"{company}: deal page {url}")

    execute("view link", {"company": company, "url": url}, body)


@view_app.command("sync")
def sync_command(
    company: Company, json_output: Annotated[bool, json_option("Print JSON.")] = False
) -> None:
    """Write the deal page's two files, for Claude to publish to its link."""

    def body(run: Run) -> None:
        data = sync.sync(run.root, company)
        lines = [
            f"{company}: publish {' and '.join(data['files'])} from {data['dir']}",
            f"  link: {data['url'] or 'none yet (fin view link)'}",
        ]
        echo(data, lines, json_output)

    execute("view sync", {"company": company}, body)


@view_app.command("apply")
def apply_command(
    company: Company,
    presses: Annotated[
        list[str],
        typer.Argument(
            help="Presses as the page recorded them: <action>:<ids or gate>@<hash>[:<reason>]."
        ),
    ],
) -> None:
    """Take the decisions the user pressed on the deal page, one run each. Run it only with the
    presses the page recorded; the hook asks the user first, naming each row. Refused when a row
    changed since it was pressed (E008)."""

    def check(run: Run) -> None:
        sync.check(run.root, company, presses)

    execute("view apply", {"company": company, "presses": presses}, check)
    for result in actions.apply(data_dir(), company, presses):
        show(result)

"""`fin template propose|confirm|reject|withdraw|list|show`: the data folder's templates (a report's
template, the data pack list, the inquiry checklist; `fin.data_templates`). Claude proposes a text;
only the user confirms or rejects it and withdraws a confirmed one (`fin.services.templates`)."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin import actor
from fin.audit.logger import Run, execute
from fin.cli.core import app
from fin.data_templates import FILES
from fin.output.as_json import json_option
from fin.paths import data_dir
from fin.services import templates as services
from fin.services.result import ActionResult, Refused, as_data, show

template_app = typer.Typer(
    no_args_is_help=True,
    help="The data folder's templates: propose, confirm, reject, withdraw, list, show.",
)
app.add_typer(template_app, name="template")

Name = Annotated[str, typer.Argument(help=f"The template: {', '.join(FILES)}.")]
JsonOption = Annotated[bool, json_option("Print JSON.")]


def _done(result: ActionResult, json_output: bool) -> None:
    if not json_output:
        show(result)
        return
    typer.echo(json.dumps(as_data(result), default=str))
    if isinstance(result, Refused):
        raise typer.Exit(result.exit_code)


def _decide(name: str, target: str, json_output: bool) -> None:
    who = actor.from_environment()
    _done(services.decide_template(data_dir(), name, target, via="cli", actor=who), json_output)


@template_app.command("propose")
def template_propose(
    name: Name,
    source: Annotated[Path, typer.Option("--from", help="The proposed text (a file).")],
    json_output: JsonOption = False,
) -> None:
    """Propose a text for a template: fin checks it as the command that reads it would and stores
    it proposed. Nothing in the data folder changes until the user confirms it."""
    who = actor.from_environment()
    _done(services.propose_template(data_dir(), name, source, via="cli", actor=who), json_output)


@template_app.command("confirm")
def template_confirm(name: Name, json_output: JsonOption = False) -> None:
    """Confirm the proposed version, when the user says: fin writes it into the data folder (the
    file it replaces is backed up and its version withdrawn). With nothing proposed, confirms the
    file in the data folder as it is."""
    _decide(name, "confirmed", json_output)


@template_app.command("reject")
def template_reject(name: Name, json_output: JsonOption = False) -> None:
    """Reject the proposed version, when the user says; it stays listed with its run."""
    _decide(name, "rejected", json_output)


@template_app.command("withdraw")
def template_withdraw(name: Name, json_output: JsonOption = False) -> None:
    """Withdraw the confirmed version (or set aside a file never confirmed), when the user says:
    the file is backed up and removed and fin's own applies again."""
    _decide(name, "withdrawn", json_output)


@template_app.command("list")
def template_list(json_output: JsonOption = False) -> None:
    """Every template: in the data folder or fin's, confirmed or not, and a version proposed."""

    def body(run: Run) -> None:
        found = services.list_templates(run.root)
        lines = [f"{t['report']}: {t['state']}" + (", a version proposed" if t["proposed"] else "")
                 for t in found]  # fmt: skip
        typer.echo(json.dumps(found, indent=2, default=str) if json_output else "\n".join(lines))

    execute("template list", {"json": json_output}, body)


@template_app.command("show")
def template_show(name: Name, json_output: JsonOption = False) -> None:
    """One template: its state and every stored version with its status and who decided it."""

    def body(run: Run) -> None:
        data = services.show_template(run.root, name)
        lines = [f"{data['report']}: {data['state']} ({data['path']})"]
        lines += [f"  #{v['template_id']} {v['status']} by {v['actor_label']}, sha256 {v['sha256']}"
                  for v in data["versions"]]  # fmt: skip
        typer.echo(json.dumps(data, indent=2, default=str) if json_output else "\n".join(lines))

    execute("template show", {"name": name, "json": json_output}, body)

"""`fin profile propose|confirm|reject|withdraw|list|show`: column profiles (SPEC-23 row 1). Claude
writes a draft from the header lines E807 lists (docs/development.md) and proposes it; fin previews
the file with it and stores it proposed; only the user confirms or rejects it and withdraws a
confirmed one (`fin.services.profiles`)."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin import actor
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.extract.profiles import KINDS
from fin.output.as_json import json_option
from fin.paths import data_dir
from fin.services import profiles as services
from fin.services.result import Refused, as_data, show

profile_app = typer.Typer(
    no_args_is_help=True,
    help="Column profiles: propose a mapping for a file; confirm, reject, withdraw, list, show.",
)
app.add_typer(profile_app, name="profile")

Key = Annotated[str, typer.Argument(help="The profile's name (or its #id).")]
ShowKey = Annotated[
    str, typer.Argument(help="The profile's name, its #id, or the sha256 a loaded file recorded.")
]
JsonOption = Annotated[bool, json_option("Print JSON.")]


def _echo(data: object, lines: list[str], json_output: bool) -> None:
    typer.echo(json.dumps(data, indent=2, default=str) if json_output else "\n".join(lines))


def _decided(result: services.ActionResult, json_output: bool) -> None:
    if not json_output:
        show(result)
        return
    typer.echo(json.dumps(as_data(result), default=str))
    if isinstance(result, Refused):
        raise typer.Exit(result.exit_code)


@profile_app.command("propose")
def profile_propose(
    company: Annotated[str, typer.Argument(callback=check_company, help="Company, e.g. kestrel.")],
    path: Annotated[Path, typer.Argument(help="The file the draft maps.")],
    kind: Annotated[str, typer.Option("--kind", help=f"{' or '.join(KINDS)}.")],
    source: Annotated[Path, typer.Option("--from", help="The draft profile (TOML).")],
    name: Annotated[
        str | None, typer.Option("--name", help="The profile's name. Default: the draft's stem.")
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """Check Claude's draft, load the file with it in a transaction that is rolled back, and store
    the draft as proposed. Prints the preview: each header and its field, the unmapped headers,
    the period, the unit and where it came from, the first rows, and the checks that do not tie.
    Nothing is loaded; the user confirms the profile, then the file is loaded again. With --json the
    preview is data too (`preview`), as `fin profile show --json` gives it."""
    kept: dict[str, object] = {}
    result = services.propose(
        data_dir(), company, path, kind, source, name, via="cli", actor=actor.from_environment(),
        kept=kept,
    )  # fmt: skip
    if json_output and result.ok:
        typer.echo(json.dumps(as_data(result) | kept, default=str))
        return
    _decided(result, json_output)


@profile_app.command("confirm")
def profile_confirm(key: Key, json_output: JsonOption = False) -> None:
    """Confirm a proposed profile, when the user says: ingest and the data room then use it."""
    result = services.decide(
        data_dir(), key, "confirmed", via="cli", actor=actor.from_environment()
    )
    _decided(result, json_output)


@profile_app.command("reject")
def profile_reject(key: Key, json_output: JsonOption = False) -> None:
    """Reject a proposed profile, when the user says; it stays stored, never used."""
    result = services.decide(data_dir(), key, "rejected", via="cli", actor=actor.from_environment())
    _decided(result, json_output)


@profile_app.command("withdraw")
def profile_withdraw(key: Key, json_output: JsonOption = False) -> None:
    """Withdraw a confirmed profile, when the user says: it no longer reads a file (files it read
    stay loaded). It stays listed, withdrawn, with who withdrew it; its name stays used."""
    who = actor.from_environment()
    result = services.decide(data_dir(), key, "withdrawn", via="cli", actor=who)
    _decided(result, json_output)


@profile_app.command("list")
def profile_list(
    kind: Annotated[str | None, typer.Option("--kind", help="Profiles of one kind.")] = None,
    status: Annotated[
        str | None, typer.Option("--status", help="proposed, confirmed, rejected or withdrawn.")
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """The shipped profiles and the data folder's, with status and who proposed them."""

    def body(run: Run) -> None:
        found = services.list_profiles(run.root, kind, status)
        _echo(found, services.format_list(found), json_output)

    execute("profile list", {"kind": kind, "status": status, "json": json_output}, body)


@profile_app.command("show")
def profile_show(key: ShowKey, json_output: JsonOption = False) -> None:
    """One profile: its text, its hash, and the preview fin showed when it was proposed."""

    def body(run: Run) -> None:
        data = services.show(run.root, key)
        _echo(data, services.format_show(data), json_output)

    execute("profile show", {"profile": key, "json": json_output}, body)

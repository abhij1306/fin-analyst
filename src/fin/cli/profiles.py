"""`fin profile propose|confirm|reject|withdraw|list|show`: column profiles (SPEC-23 row 1). fin
drafts a profile from the headers of a file (or takes a draft Claude wrote, docs/development.md),
previews the file with it and stores it proposed; only the user confirms or rejects it and
withdraws a confirmed one (`fin.services.profiles`)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer

from fin import actor
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.extract.profiles import KINDS
from fin.output.as_json import echo, json_option
from fin.output.listed import FullOption
from fin.paths import data_dir
from fin.services import profiles as services
from fin.services.result import Refused, as_data, show

profile_app = typer.Typer(
    no_args_is_help=True,
    help="Column profiles: propose a mapping for a file; confirm, reject, withdraw, list, show.",
)
app.add_typer(profile_app, name="profile")

Key = Annotated[str, typer.Argument(help="The profile's name (or its #id).")]
Keys = Annotated[list[str], typer.Argument(help="The profiles' names or ids, a range too (4-17).")]
ShowKey = Annotated[
    str, typer.Argument(help="The profile's name, its #id, or the sha256 a loaded file recorded.")
]
AsOnOption = Annotated[
    datetime | None,
    typer.Option(
        "--as-on",
        formats=["%Y-%m-%d"],
        help="For a file that states no date or period: the date it is as on, from the user.",
    ),
]
JsonOption = Annotated[bool, json_option("Print JSON.")]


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
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="The files to map. Default: every file of the company's folders whose name says "
            "a kind and no profile reads."
        ),
    ] = None,
    kind: Annotated[
        str | None,
        typer.Option("--kind", help=f"{' or '.join(KINDS)}. Default: the one its headers fit."),
    ] = None,
    source: Annotated[
        Path | None,
        typer.Option("--from", help="A draft of your own (TOML), for one file. Default: fin's."),
    ] = None,
    name: Annotated[
        str | None, typer.Option("--name", help="The profile's name. Default: the file's.")
    ] = None,
    as_on: AsOnOption = None,
    json_output: JsonOption = False,
) -> None:
    """Draft a profile from each file's own headers and store it as proposed. Prints a short
    preview of what each file would load as: the period, the row count and totals, field = header,
    the headers left over, the unit the file states and what does not tie. Nothing is loaded; the
    user confirms the profiles, then `fin ingest <co>` loads the files. With --json each preview is
    data (`proposed`), the first rows with it."""
    if source is not None and len(paths or []) != 1:
        raise typer.BadParameter("--from maps one file")
    if as_on is not None and not paths:
        raise typer.BadParameter("--as-on needs the files it dates")
    if kind is not None and kind not in KINDS:
        raise typer.BadParameter(f"--kind takes {' or '.join(KINDS)}")
    kept: dict[str, object] = {}
    result = services.propose(
        data_dir(), company, paths or [], kind, source, name, via="cli",
        as_on=as_on.date() if as_on is not None else None,
        actor=actor.from_environment(), kept=kept,
    )  # fmt: skip
    if not json_output:
        show(result)
        return
    typer.echo(json.dumps(as_data(result) | kept, default=str))
    if isinstance(result, Refused):
        raise typer.Exit(result.exit_code)


@profile_app.command("confirm")
def profile_confirm(keys: Keys, json_output: JsonOption = False) -> None:
    """Confirm proposed profiles, when the user says: ingest then uses them."""
    who = actor.from_environment()
    result = services.decide(data_dir(), keys, "confirmed", via="cli", actor=who)
    _decided(result, json_output)


@profile_app.command("reject")
def profile_reject(key: Key, json_output: JsonOption = False) -> None:
    """Reject a proposed profile, when the user says; it stays stored, never used."""
    by = actor.from_environment()
    result = services.decide(data_dir(), [key], "rejected", via="cli", actor=by)
    _decided(result, json_output)


@profile_app.command("withdraw")
def profile_withdraw(key: Key, json_output: JsonOption = False) -> None:
    """Withdraw a confirmed profile, when the user says: it no longer reads a file (files it read
    stay loaded). It stays listed, withdrawn, with who withdrew it; its name stays used."""
    who = actor.from_environment()
    result = services.decide(data_dir(), [key], "withdrawn", via="cli", actor=who)
    _decided(result, json_output)


@profile_app.command("list")
def profile_list(
    kind: Annotated[str | None, typer.Option("--kind", help="Profiles of one kind.")] = None,
    status: Annotated[
        str | None, typer.Option("--status", help="proposed, confirmed, rejected or withdrawn.")
    ] = None,
    json_output: JsonOption = False,
    full: FullOption = False,
) -> None:
    """The data folder's profiles with their status, and how many fin ships (--full: each)."""

    def body(run: Run) -> None:
        found = services.list_profiles(run.root, kind, status)
        echo(found, services.format_list(found, full or kind is not None), json_output)

    execute("profile list", {"kind": kind, "status": status, "json": json_output}, body)


@profile_app.command("show")
def profile_show(key: ShowKey, json_output: JsonOption = False) -> None:
    """One profile: its text and the preview fin showed when it was proposed (--json: and its
    hash)."""

    def body(run: Run) -> None:
        data = services.show(run.root, key)
        echo(data, services.format_show(data), json_output)

    execute("profile show", {"profile": key, "json": json_output}, body)

"""The `--json` option every reading or reporting command takes (SPEC-23 row 2). FIN_OUTPUT=json
turns it on for every command, and makes a failure print one JSON object
(`fin.audit.logger.json_mode`)."""

import json
import os
from typing import Any

import typer

META = "fin.json"


def from_environment(ctx: typer.Context, value: bool) -> bool:
    """`--json`, or FIN_OUTPUT=json; kept on the command's context, where the run reads it
    whatever the command calls the option (`fin.audit.logger.json_mode`)."""
    chosen = value or os.environ.get("FIN_OUTPUT", "").lower() == "json"
    ctx.meta[META] = chosen
    return chosen


def requested() -> bool:
    """Whether the command being run was given `--json`."""
    from typer._click.globals import get_current_context

    ctx = get_current_context(silent=True)
    return bool(ctx is not None and ctx.meta.get(META))


def json_option(help_text: str = "Print JSON.") -> Any:
    """The `--json` option, with `help_text`."""
    return typer.Option(
        "--json", callback=from_environment, help=f"{help_text} FIN_OUTPUT=json does the same."
    )


def echo(data: Any, text: str | list[str], json_output: bool) -> None:
    """Print `data` as indented JSON when `json_output`, else `text` (a list one line each)."""
    if json_output:
        print_json(data)
    else:
        typer.echo(text if isinstance(text, str) else "\n".join(text))


def print_json(data: Any) -> None:
    """Print `data` as indented JSON (a value JSON cannot hold as its text)."""
    typer.echo(json.dumps(data, indent=2, default=str))

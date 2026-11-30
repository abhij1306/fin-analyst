"""The `--json` option every reading or reporting command takes (SPEC-23 row 2). FIN_OUTPUT=json
turns it on for every command, and makes a failure print one JSON object
(`fin.audit.logger.json_mode`)."""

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

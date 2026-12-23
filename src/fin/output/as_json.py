"""The `--json` option every reading or reporting command takes (SPEC-23 row 2). FIN_OUTPUT=json
turns it on for every command, and makes a failure print one JSON object
(`fin.audit.logger.json_mode`)."""

import json
import os
from typing import Any

import typer

META = "fin.json"
WIDTH = 400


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


def dumps(data: Any) -> str:
    """`data` as JSON without indentation: a value that fits WIDTH is one line, a longer list or
    object has a line per item (a value JSON cannot hold as its text)."""
    text = json.dumps(data, default=str)
    if len(text) <= WIDTH or not isinstance(data, list | dict):
        return text
    if isinstance(data, list):
        return "[\n" + ",\n".join(map(dumps, data)) + "\n]"
    return "{\n" + ",\n".join(f"{json.dumps(str(k))}: {dumps(v)}" for k, v in data.items()) + "\n}"


def echo(data: Any, text: str | list[str], json_output: bool) -> None:
    """Print `data` as JSON when `json_output`, else `text` (a list one line each)."""
    if json_output:
        print_json(data)
    else:
        typer.echo(text if isinstance(text, str) else "\n".join(text))


def print_json(data: Any) -> None:
    """Print `data` as JSON (`dumps`)."""
    typer.echo(dumps(data))

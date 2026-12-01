"""`fin error` (SPEC-23 row 2): what an error code means and what to do next."""

import json
from typing import Annotated

import typer

from fin.audit import codes
from fin.audit.logger import Run, execute
from fin.cli.core import app
from fin.output.as_json import json_option

JsonOption = Annotated[bool, json_option()]


@app.command("error")
def error_command(
    code: Annotated[str, typer.Argument(help="An error code, e.g. E807.")],
    json_output: JsonOption = False,
) -> None:
    """What an error code means and what to do next (the row of docs/errors.md). E014 for a code
    fin does not have."""

    def body(run: Run) -> None:
        found = codes.row(code)
        data = {"code": found.code, "meaning": found.meaning, "next": found.next}
        if json_output:
            typer.echo(json.dumps(data))
        else:
            typer.echo(f"{found.code}: {found.meaning}\nnext: {found.next}")

    execute("error", {"code": code, "json": json_output}, body, audit_required=False)

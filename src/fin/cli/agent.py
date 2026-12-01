"""`fin plan` and `fin error` (SPEC-23 row 2): what applies, ran and is stale for a company, and
what an error code means and what to do next."""

import json
from typing import Annotated

import typer

from fin.audit import codes
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.output.as_json import json_option
from fin.services.plan import format_plan, plan

JsonOption = Annotated[bool, json_option()]


@app.command("plan")
def plan_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    json_output: JsonOption = False,
) -> None:
    """Per reconciliation, recast and forensic test of the open engagement, per period: applies,
    cannot run (and what it needs), ran (when, on which input hash) or stale; then the gates and the
    value and source of every playbook rule. Runs and approves nothing."""

    def body(run: Run) -> None:
        data = plan(run, company)
        typer.echo(json.dumps(data, default=str) if json_output else "\n".join(format_plan(data)))

    execute("plan", {"company": company, "json": json_output}, body)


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

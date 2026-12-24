"""`fin payroll confirm-unit <company> <file> --annual|--monthly|--months <n>`: record the
user's statement of a payroll snapshot's unit
(`fin.services.decisions.confirm_payroll_unit`). The gross salary and CTC
columns are read as annual rupees; fin cannot tell, so the user confirms, and gate G1 waits for
it."""

from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.diligence import headcount
from fin.output.as_json import json_option, print_json
from fin.paths import data_dir
from fin.services import decisions
from fin.services.result import show

payroll_app = typer.Typer(
    no_args_is_help=True, help="Payroll snapshot: confirm its unit, see the headcount."
)
app.add_typer(payroll_app, name="payroll")


@payroll_app.command("confirm-unit")
def confirm_unit(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    files: Annotated[list[str], typer.Argument(help="Payroll files, each by its name or file_id.")],
    annual: Annotated[
        bool, typer.Option("--annual", help="The user says amounts are annual.")
    ] = False,
    monthly: Annotated[
        bool, typer.Option("--monthly", help="The user says amounts are monthly.")
    ] = False,
    months: Annotated[
        int | None,
        typer.Option(
            "--months",
            min=1,
            max=11,
            help="The user says amounts are the total of this many months (a part year's file).",
        ),
    ] = None,
) -> None:
    """Record the unit the user says loaded payroll files' gross salary and CTC are in. Run it
    only when the user says which; fin warns at load when the amounts look monthly."""
    if [annual, monthly, months is not None].count(True) != 1:
        raise typer.BadParameter(
            "give exactly one of --annual, --monthly and --months (the user says which)"
        )
    unit = "annual" if annual else "monthly"
    show(
        decisions.confirm_payroll_unit(
            data_dir(),
            company,
            files,
            unit=unit,
            months=months,
            via="cli",
            actor=from_environment(),
        )
    )


@payroll_app.command("headcount")
def headcount_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
) -> None:
    """Headcount per snapshot date by the function the playbook names, top earners as tokens, and
    attrition when the snapshots show the leavers, beside the stated headcount figures."""

    def body(run: Run) -> None:
        result = headcount.collect(run, company)
        if json_output:
            payload = result | {
                "rule": {"value": result["rule"].value, "source": result["rule"].source}
            }
            print_json(payload)
            return
        typer.echo(headcount.format_headcount(result))

    execute("payroll headcount", {"company": company, "json": json_output}, body)

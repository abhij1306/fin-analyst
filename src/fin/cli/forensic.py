"""`fin forensic run|status|flags`: the forensic tests (SPEC-18, fin.forensic).

A flag is the company's to explain: Claude drafts a query for it (`fin query raise --flags`) and
the user approves it; nothing is changed to clear a flag. Every command calls
`fin.services.forensic`."""

from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app
from fin.diligence.cli_options import CompanyArg, JsonOption, period_option
from fin.diligence.engagement import rupees
from fin.forensic.status import summary_lines
from fin.output.as_json import print_json
from fin.output.listed import FullOption, echo_rows
from fin.paths import data_dir
from fin.services import forensic as services
from fin.services.result import show

forensic_app = typer.Typer(
    no_args_is_help=True,
    help="Forensic tests: flags for the company to explain, never scores.",
)
app.add_typer(forensic_app, name="forensic")

TestOption = Annotated[
    str | None, typer.Option("--test", help="Only this test, e.g. je_round (see status).")
]
PeriodOption = Annotated[
    str | None,
    typer.Option("--period", callback=period_option, help="Only this period, e.g. FY25."),
]


@forensic_app.command("run")
def forensic_run(
    company: CompanyArg,
    test: TestOption = None,
    period: PeriodOption = None,
    json_output: JsonOption = False,
) -> None:
    """Run the forensic tests for the open engagement's periods. Every run is kept; the latest is
    current."""
    result = services.run_tests(
        data_dir(), company, test, period, via="cli", actor=from_environment()
    )
    show(result, json_output)


@forensic_app.command("status")
def forensic_status(company: CompanyArg, json_output: JsonOption = False) -> None:
    """Each test per period: ran (flags, how many at or above the threshold), stale, too few
    entries (the count and the minimum), cannot run (what it needs) or not run."""

    def body(run: Run) -> None:
        rows = services.read_status(run, data_dir(), company)
        if json_output:
            print_json(rows)
            return
        typer.echo("\n".join(summary_lines(rows)))

    execute("forensic status", {"company": company, "json": json_output}, body)


FLAGS_ROOM = 3_000
"""Characters of flags printed without `--full`: the first 15 or so."""


def flag_line(row: dict) -> str:  # type: ignore[type-arg]
    query = f"; query #{row['query_id']} ({row['query_status']})" if row.get("query_id") else ""
    stale = " [stale]" if row["stale"] else ""
    over = "" if row["over_threshold"] else " (below the threshold)"
    related = f" [related: {row['related']}]" if row["related"] else ""
    ledger = f" {row['ledger']}:" if row["ledger"] else ""
    return (
        f"#{row['flag_id']} {row['test']} {row['period']}{stale}: {rupees(row['amount'])}{over};"
        f"{ledger}{related} {row['reason']} [{row['source']}]{query}"
    )


@forensic_app.command("flags")
def forensic_flags(
    company: CompanyArg,
    test: TestOption = None,
    period: PeriodOption = None,
    over_threshold: Annotated[
        bool, typer.Option("--over-threshold", help="Only flags that can go to a query.")
    ] = False,
    json_output: JsonOption = False,
    full: FullOption = False,
) -> None:
    """The flags of the latest runs, those naming a related party first, then by
    amount, each with its source and query."""

    def body(run: Run) -> None:
        rows = services.read_flags(
            run, data_dir(), company, test=test, period=period, over_threshold=over_threshold
        )
        echo_rows(rows, json_output, flag_line, "no flags", full, FLAGS_ROOM)

    args = {"company": company, "test": test, "period": period, "over": over_threshold}
    execute("forensic flags", {**args, "json": json_output}, body)

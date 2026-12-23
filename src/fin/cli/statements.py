"""`fin statements`, `fin export` and `fin databook`."""

from collections.abc import Callable
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company, check_scope
from fin.config import DISPLAY_UNITS, Display
from fin.databook import databook, format_databook
from fin.display import display_settings
from fin.output.as_json import echo, json_option, print_json
from fin.paths import data_dir
from fin.rebuilt.compare import format_rebuilt, rebuilt_rows, select_period
from fin.services import reports
from fin.services.result import show
from fin.statement_sources import source_notes
from fin.statements import format_statements, latest_annual_period, statement_rows

LAYOUTS = ("blocks", "databook")


def _one_of(choices: tuple[str, ...]) -> Callable[[str | None], str | None]:
    """A typer callback refusing a value not in `choices`."""

    def check(value: str | None) -> str | None:
        if value is not None and value not in choices:
            raise typer.BadParameter(f"{value!r}; use one of {', '.join(choices)}")
        return value

    return check


def _refuse_combinations(rebuilt: bool, scope: str | None, layout: str, extras: bool) -> None:
    """Refuse options the chosen mode would ignore."""
    if rebuilt and scope == "consolidated":
        raise typer.BadParameter(
            "the rebuilt statements are standalone (one company's trial balance)",
            param_hint="--scope",
        )
    if extras and layout != "databook":
        raise typer.BadParameter("needs --layout databook", param_hint="--of-revenue/--yoy")
    if rebuilt and layout == "databook":
        raise typer.BadParameter("--rebuilt has its own layout", param_hint="--layout")


def _show_rebuilt(
    run: Run, company: str, period: str | None, display: Display, json_output: bool
) -> None:
    result = rebuilt_rows(run.root, company, period, display)
    if period is None:
        result = select_period(result, latest_annual_period(result["rows"]))
    if json_output:
        shown = {key: value for key, value in result.items() if key != "display"}
        print_json(shown)
    else:
        typer.echo(format_rebuilt(company, result))


def _noted(run: Run, company: str, text: str, rows: list[dict[str, Any]]) -> str:
    """The statements, then which document each period two documents give differently is from."""
    notes = source_notes(run.root, company, {(row["period"], row["scope"]) for row in rows})
    return "\n".join([text, *(["", *notes] if notes else [])])


@app.command("statements")
def statements_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    period: Annotated[
        str | None,
        typer.Option("--period", help="FY25, FY26-Q1, ... Default: the latest fiscal year."),
    ] = None,
    scope: Annotated[
        str | None,
        typer.Option(
            "--scope", callback=check_scope, help="standalone or consolidated. Default: both."
        ),
    ] = None,
    json_output: Annotated[bool, json_option("Print JSON rows.")] = False,
    rebuilt: Annotated[
        bool,
        typer.Option(
            "--rebuilt",
            help="Reported, rebuilt from the trial balance and difference side by side "
            "(standalone).",
        ),
    ] = False,
    layout: Annotated[
        str,
        typer.Option(
            "--layout",
            callback=_one_of(LAYOUTS),
            help="blocks (one period at a time) or databook (lines as rows, every period as a "
            "column, subtotals marked).",
        ),
    ] = "blocks",
    unit: Annotated[
        str | None,
        typer.Option(
            "--unit",
            callback=_one_of(tuple(DISPLAY_UNITS)),
            help="rupees, thousands, lakhs, millions or crores. Default: config.toml [display].",
        ),
    ] = None,
    of_revenue: Annotated[
        bool, typer.Option("--of-revenue", help="Databook: each P&L line as a % of revenue.")
    ] = False,
    yoy: Annotated[
        bool, typer.Option("--yoy", help="Databook: growth on the same period a year before.")
    ] = False,
) -> None:
    """Show the profit and loss, balance sheet and cash flow in the standard account order, with
    an "Unmapped / other" line wherever a printed subtotal is not explained by its mapped lines.
    Money is in the display unit (config.toml [display], or --unit), converted in SQL.
    With --rebuilt: each line as reported, as rebuilt from the trial balance, and the difference.
    With --layout databook: every period (or --period) as a column."""
    _refuse_combinations(rebuilt, scope, layout, of_revenue or yoy)

    def body(run: Run) -> None:
        display = display_settings(run.root, company, unit)
        if rebuilt:
            _show_rebuilt(run, company, period, display, json_output)
            return
        rows = statement_rows(run.root, company, period, scope, display)
        if layout == "databook":
            extras = tuple(k for k, on in (("of_revenue", of_revenue), ("yoy", yoy)) if on)
            tables = databook(rows, display, extras)
            text = _noted(run, company, format_databook(company, tables), rows)
            echo(tables, text, json_output)
            return
        if period is None:
            latest = latest_annual_period(rows)
            rows = [row for row in rows if row["period"] == latest]
        text = _noted(run, company, format_statements(company, rows, display), rows)
        echo(rows, text, json_output)

    params = {
        "company": company, "period": period, "scope": scope, "rebuilt": rebuilt,
        "layout": layout, "unit": unit, "of_revenue": of_revenue, "yoy": yoy,
    }  # fmt: skip
    execute("statements", params, body)


@app.command("export")
def export_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
) -> None:
    """Write reports/<company>/<company>_financials.xlsx: the standard statements in the databook
    layout, every period side by side (one sheet per statement and scope), in the display unit
    (config.toml [display]), each figure's source in its cell comment; and a Metrics sheet."""

    show(reports.export_statements(data_dir(), company, via="cli", actor=from_environment()))


@app.command("databook")
def databook_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
) -> None:
    """Write exports/<company>/databook/<run_id>/databook.xlsx for the latest engagement, never
    replacing an earlier one: a values-only Summary, the statements, adjusted EBITDA in both views,
    the bridge, working capital, net debt, revenue, management figures against the books, each
    figure's evidence class, and a Checks sheet whose rows must read 0 (marked when not). A
    manifest.json beside it names the data hash. E873 without an engagement."""

    show(reports.build_databook(data_dir(), company, via="cli", actor=from_environment()))

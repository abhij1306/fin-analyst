"""`fin schema` (the views for questions), `fin views refresh` and `fin metric
propose|confirm|reject|list|remove` (saved metrics, SPEC-23 row 3)."""

import json
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_optional_company
from fin.metrics.export import refresh_analytics
from fin.metrics.formula import PERIODS, UNITS
from fin.metrics.saved import decide, list_metrics, propose, show
from fin.output.as_json import json_option
from fin.query.guide import QUESTION_VIEWS, describe, format_schema
from fin.services.views import refresh

metric_app = typer.Typer(
    no_args_is_help=True,
    help="Saved metrics: propose, confirm, reject, withdraw, list, show.",
)
app.add_typer(metric_app, name="metric")
views_app = typer.Typer(no_args_is_help=True, help="The views of the company databases.")
app.add_typer(views_app, name="views")

CompanyOption = Annotated[
    str | None,
    typer.Option(
        "--company",
        callback=check_optional_company,
        help="Save for this company only; without it, for every company.",
    ),
]


def refreshed(run: Run, company: str | None) -> dict[str, Any]:
    """Refresh the analytics (of the company, or every company) and say so inside the JSON, which
    is all `fin metric propose|confirm|reject|remove` print (SPEC-23 row 2)."""
    refresh = refresh_analytics(run, None if company is None else [company])
    return {"refreshed": {"companies": refresh.companies, "metric_rows": refresh.metric_rows}}


def _check_view(value: str | None) -> str | None:
    if value is not None and value not in QUESTION_VIEWS:
        raise typer.BadParameter(f"use one of: {', '.join(QUESTION_VIEWS)}")
    return value


def _check_unit(value: str) -> str:
    if value not in UNITS:
        raise typer.BadParameter(f"use one of: {', '.join(UNITS)}")
    return value


def _check_periods(value: str | None) -> str | None:
    if value is not None and value not in PERIODS:
        raise typer.BadParameter(f"use one of: {', '.join(PERIODS)}")
    return value


@app.command("schema")
def schema_command(
    company: Annotated[
        str | None,
        typer.Argument(callback=check_optional_company, help="Company name (optional)."),
    ] = None,
    table: Annotated[
        str | None, typer.Option("--table", callback=_check_view, help="One view only.")
    ] = None,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
) -> None:
    """The views meant for questions (current_facts, fact_sources, standard_statements, metrics,
    metric_inputs, metric_definitions, document_facts): columns, types, what each holds and an
    example query. Read it before writing `fin sql`."""

    def body(run: Run) -> None:
        views = describe(run.root, company, table)
        typer.echo(json.dumps(views, indent=2) if json_output else format_schema(views))

    execute("schema", {"company": company, "table": table, "json": json_output}, body)


@metric_app.command("propose")
def metric_propose(
    name: Annotated[str, typer.Argument(help="Metric name, e.g. cfo_to_revenue.")],
    formula: Annotated[
        str,
        typer.Argument(
            help="Accounts and metrics with + - * / ( ), before() and quarter_before()."
        ),
    ],
    unit: Annotated[
        str, typer.Option("--unit", callback=_check_unit, help="ratio|times|rupees|days|count.")
    ],
    label: Annotated[str, typer.Option("--label", help="The name the report shows.")],
    category: Annotated[
        str, typer.Option("--category", help="A report category (profitability...) or a new name.")
    ],
    definition: Annotated[str, typer.Option("--definition", help="What it means, in words.")],
    company: CompanyOption = None,
    category_title: Annotated[
        str | None,
        typer.Option(
            "--category-title",
            help="A new category's section title in the report (default: its name in words).",
        ),
    ] = None,
    periods: Annotated[
        str | None,
        typer.Option(
            "--periods",
            callback=_check_periods,
            help="annual|quarter|all (default: what the formula allows).",
        ),
    ] = None,
) -> None:
    """Propose a metric built from accounts and metrics: fin checks it and shows its values for
    the latest periods; it is computed only once the user confirms it (`fin metric confirm`)."""

    def body(run: Run) -> None:
        saved = propose(run, name, formula, unit=unit, label=label, category=category,
                        definition=definition, company=company, periods=periods,
                        category_title=category_title, actor=from_environment())  # fmt: skip
        typer.echo(json.dumps(saved, indent=2, default=str))

    args = {"name": name, "formula": formula, "unit": unit, "label": label, "category": category}
    args |= {"category_title": category_title}
    execute("metric propose", args | {"definition": definition, "company": company}, body)


def _decide(command: str, name: str, target: str, company: str | None) -> None:
    def body(run: Run) -> None:
        decided = decide(run, name, target, company, actor=from_environment())
        typer.echo(json.dumps(decided | refreshed(run, company), indent=2, default=str))

    execute(command, {"name": name, "company": company}, body)


@metric_app.command("confirm")
def metric_confirm(
    name: Annotated[str, typer.Argument(help="The proposed metric.")],
    company: CompanyOption = None,
) -> None:
    """Confirm a proposed metric, when the user says so: from now on it is computed with the
    built-in metrics, is in metric_definitions under its category and traces to its inputs."""
    _decide("metric confirm", name, "confirmed", company)


@metric_app.command("reject")
def metric_reject(
    name: Annotated[str, typer.Argument(help="The proposed metric.")],
    company: CompanyOption = None,
) -> None:
    """Reject a proposed metric, when the user says so. It stays listed with its run."""
    _decide("metric reject", name, "rejected", company)


@metric_app.command("list")
def metric_list(
    company: Annotated[
        str | None,
        typer.Argument(callback=check_optional_company, help="Company (optional)."),
    ] = None,
) -> None:
    """The metrics saved for a company (its own and the shared ones), or the shared ones, with
    their status (proposed, confirmed, rejected) and who decided them."""

    def body(run: Run) -> None:
        typer.echo(json.dumps(list_metrics(run.root, company), indent=2, default=str))

    execute("metric list", {"company": company}, body)


@metric_app.command("withdraw")
def metric_withdraw(
    name: Annotated[str, typer.Argument(help="The confirmed metric.")],
    company: CompanyOption = None,
) -> None:
    """Withdraw a confirmed metric, when the user says so: the company's with --company, else the
    one saved for every company. It is no longer computed; it stays listed, withdrawn, with who
    withdrew it, and its name stays used. Refused while another saved metric, a saved check or the
    rule report_key_metrics names it."""
    _decide("metric withdraw", name, "withdrawn", company)


@metric_app.command("show")
def metric_show(
    name: Annotated[str, typer.Argument(help="The saved metric.")],
    company: CompanyOption = None,
) -> None:
    """One saved metric of any status: its formula, who decided it and its values when proposed."""

    def body(run: Run) -> None:
        typer.echo(json.dumps(show(run.root, name, company), indent=2, default=str))

    execute("metric show", {"name": name, "company": company}, body)


@views_app.command("refresh")
def views_refresh(
    company: Annotated[
        str | None,
        typer.Argument(callback=check_optional_company, help="Company (default: every company)."),
    ] = None,
) -> None:
    """Re-create the views of each company database from this fin's schema files and install its
    saved metrics, after a backup. Views hold no data; `fin update` runs this."""

    def body(run: Run) -> None:
        for line in refresh(run, company):
            typer.echo(line)

    execute("views refresh", {"company": company}, body)

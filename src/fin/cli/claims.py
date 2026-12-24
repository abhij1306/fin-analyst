"""`fin claims add|list|drop|query` (SPEC-22 item 2) and `fin sources list|use`: management figures
against the books, and which document's statement is used where two give the same period. The logic
is in `fin.claims.store` and `fin.statement_sources`."""

from collections.abc import Callable
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.claims import MEASURES
from fin.claims import store as claims
from fin.cli.core import app, check_company
from fin.diligence.queries import said
from fin.display import chat_money
from fin.output.as_json import json_option, print_json
from fin.statement_sources import format_case, format_choice, list_sources, use_document

claims_app = typer.Typer(
    no_args_is_help=True,
    help="Management figures (MIS, a deck, the user's words) against the books; never facts.",
)
app.add_typer(claims_app, name="claims")
sources_app = typer.Typer(
    no_args_is_help=True,
    help="Which document's statement is used where two loaded ones give the same period.",
)
app.add_typer(sources_app, name="sources")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]
ClaimId = Annotated[int, typer.Argument(help="The figure's #id from fin claims list.")]
JsonOption = Annotated[bool, json_option("Print JSON.")]


def _show(company: str, result: dict, money: Callable[[Any], str]) -> None:
    if not result["open"]:
        typer.echo(f"{company} has no open engagement: management figures belong to one")
        return
    for line in claims.format_rules(result["rules"]):
        typer.echo(line)
    shown = [claims.format_claim(row, money) for row in result["claims"]]
    typer.echo("\n".join(shown) or "no management figures")


@claims_app.command("add")
def add_command(
    company: Company,
    measure: Annotated[str, typer.Option("--measure", help=", ".join(MEASURES) + ".")],
    period: Annotated[str, typer.Option("--period", help="A period of the open engagement.")],
    value: Annotated[
        str, typer.Option("--value", help="As stated: rupees, a count, or a share as 0.42.")
    ],
    part: Annotated[
        str | None,
        typer.Option(
            "--part",
            help="The product line (revenue_by_product_line) or the class (revenue_by_class).",
        ),
    ] = None,
    scope: Annotated[
        str | None,
        typer.Option(
            "--scope",
            help="standalone or consolidated (a group figure). Default: standalone, refused when "
            "the figure's text says group or consolidated.",
        ),
    ] = None,
    file: Annotated[
        str | None, typer.Option("--file", help="The document the figure was read from.")
    ] = None,
    ref: Annotated[str | None, typer.Option("--ref", help="Its page or sheet!cell.")] = None,
    words: Annotated[
        str | None, typer.Option("--words", help="The user's own figure, in the user's words.")
    ] = None,
) -> None:
    """Store a management figure and compare it with the books: from a document read (--file and
    --ref), or the user's own figure in the user's words (--words)."""
    actor = from_environment()

    def body(run: Run) -> None:
        row = claims.add(
            run,
            company,
            measure=measure,
            period=period,
            value=value,
            source=(file, ref, words),
            part=part,
            scope=scope,
            actor=actor,
        )
        typer.echo(f"added: {claims.format_claim(row, chat_money(run.root, company))}")
        if scope is None:
            typer.echo(
                "compared with the standalone books: a group figure needs --scope consolidated"
            )

    args = {"company": company, "measure": measure, "period": period, "value": value}
    args |= {"part": part, "scope": scope, "file": file, "ref": ref, "words": words}
    execute("claims add", args | {"actor": actor}, body)


@claims_app.command("list")
def list_command(company: Company, json_output: JsonOption = False) -> None:
    """The management figures beside the books: difference, verdict, and the figure used and why."""

    def body(run: Run) -> None:
        result = claims.compare(run.root, company)
        if json_output:
            rules = {r.rule: {"value": r.value, "source": r.source} for r in result["rules"]}
            payload = {"rules": rules, "claims": result["claims"], "open": result["open"]}
            print_json(payload)
            return
        _show(company, result, chat_money(run.root, company))

    execute("claims list", {"company": company, "json": json_output}, body)


@claims_app.command("drop")
def drop_command(company: Company, claim_id: ClaimId) -> None:
    """Set a management figure aside (kept, marked dropped)."""

    def body(run: Run) -> None:
        row = claims.drop(run, company, claim_id)
        typer.echo(f"dropped #{row['claim_id']}: {row['period']} {row['measure']}")

    execute("claims drop", {"company": company, "claim_id": claim_id}, body)


@claims_app.command("query")
def query_command(
    company: Company,
    claim_id: ClaimId,
    question: Annotated[str, typer.Option("--question", help="The question, as drafted.")],
) -> None:
    """Draft a query on topic mis_kpi with both figures; the user approves it as any query."""

    def body(run: Run) -> None:
        typer.echo(said(claims.query(run, company, claim_id, question)))

    execute("claims query", {"company": company, "claim_id": claim_id}, body)


@sources_app.command("list")
def sources_list(company: Company, json_output: JsonOption = False) -> None:
    """Each period two loaded documents give differently: the document used and why, how many lines
    differ, the lines only the other has, and the lines the user chose a document for."""

    def body(run: Run) -> None:
        result = list_sources(run.root, company)
        if json_output:
            print_json(result)
            return
        lines = [format_case(case) for case in result["cases"]]
        lines += [format_choice(choice) for choice in result["choices"]]
        typer.echo("\n".join(lines) or "no two loaded documents give a period differently")

    execute("sources list", {"company": company, "json": json_output}, body)


@sources_app.command("use")
def sources_use(
    company: Company,
    account: Annotated[str, typer.Argument(help="The line, e.g. revenue.")],
    period: Annotated[str, typer.Argument(help="Its period, e.g. FY24.")],
    document: Annotated[int, typer.Option("--document", help="The document whose figure to use.")],
    words: Annotated[str, typer.Option("--words", help="The user's words for the choice.")],
    scope: Annotated[str, typer.Option("--scope", help="standalone or consolidated.")] = (
        "standalone"
    ),
) -> None:
    """Take one line from another document than the statement's, only on the user's word, kept with
    the user's words."""
    actor = from_environment()

    def body(run: Run) -> None:
        line = (account, period, scope)
        typer.echo(format_choice(use_document(run, company, line, document, words, actor=actor)))

    args = {"company": company, "account": account, "period": period, "scope": scope}
    execute("sources use", args | {"document": document, "words": words, "actor": actor}, body)

"""`fin map ledgers|customers|products|stock`: list what waits for Claude's proposals, or store them
(split from `fin.map.commands`, which has the review side:
`fin review ... --ledgers|--customers|--products`)."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin.audit.errors import InvalidMapping
from fin.audit.logger import Run, execute
from fin.diligence import customers, ledgers, product_classes, stock_groups
from fin.diligence.customers import list_customers
from fin.diligence.engagement import company_database
from fin.diligence.ledgers import list_ledgers
from fin.map.commands import CompanyArg, map_app
from fin.map.review_commands import RUN_COLUMNS
from fin.output.as_json import json_option
from fin.output.listed import FullOption, brief, echo_rows, slim

JsonOpt = Annotated[bool, json_option("Print the list as JSON (without FILE).")]


@map_app.command("ledgers")
def map_ledgers(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(
            help="JSON list of proposals: {ledger or group, account, confidence, reason}."
        ),
    ] = None,
    json_output: JsonOpt = False,
    full: FullOption = False,
) -> None:
    """Tally ledgers -> Schedule III accounts. Without FILE: list the ledgers waiting for an
    account by Tally group. With FILE: store Claude's proposals, one for a ledger or for every
    waiting ledger of a group; nothing is confirmed (the user confirms them:
    `fin review confirm <co> <ids> --ledgers`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = list_ledgers(run, company, True)
            if json_output:
                echo_rows(slim(rows, *RUN_COLUMNS), True, ledgers.format_ledger, "", full)
            else:
                typer.echo("\n".join(ledgers.by_group(rows, full)))
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidMapping(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise InvalidMapping(f"{file}: expected a JSON list of proposals")
        count = ledgers.propose(run, company, proposals)
        typer.echo(
            f"{count} ledger proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --ledgers`"
        )

    execute("map ledgers", {"company": company, "file": file, "json": json_output}, body)


@map_app.command("customers")
def map_customers(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(help="JSON list of proposals: {customer, sector, confidence, reason}."),
    ] = None,
    master: Annotated[
        bool,
        typer.Option(
            "--from-master",
            help="Propose the industry a loaded customer master prints for each customer.",
        ),
    ] = False,
    json_output: JsonOpt = False,
    full: FullOption = False,
) -> None:
    """Customer sectors, for the sector mix. Without FILE: how many customers (tokens) wait for a
    sector and what names one (--full: each). With FILE, or --from-master: store the proposals;
    nothing is confirmed (the user confirms them:
    `fin review confirm <co> <ids> --customers`)."""

    if master and file is not None:
        raise typer.BadParameter("give FILE or --from-master, not both")

    def body(run: Run) -> None:
        if master:
            count, found = customers.propose_from_master(run, company)
            where = "no loaded table has a customer id and an industry"
            if found is not None:
                where = f"{found.column} in {found.file}; the user reviews them: "
                where += f"`fin review list {company} --customers`"
            typer.echo(f"{count} customer sector proposals stored: {where}")
            return
        if file is None:
            rows = list_customers(run, company, True)
            rows = slim(rows, *RUN_COLUMNS) if json_output else rows
            text = customers.format_customer
            if json_output or full:
                echo_rows(rows, json_output, text, "no customers waiting", full)
                return
            with company_database(run, company) as con:
                named = customers.from_master(con)
            typer.echo("\n".join(customers.waiting_text(company, rows, named)))
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidMapping(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise InvalidMapping(f"{file}: expected a JSON list of proposals")
        count = customers.propose(run, company, proposals)
        typer.echo(
            f"{count} customer sector proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --customers`"
        )

    execute("map customers", {"company": company, "file": file, "json": json_output}, body)


@map_app.command("products")
def map_products(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(
            help="JSON list of proposals: {product, class, recurring, confidence, reason}; a "
            "listed group, a pattern ('Gear*', '*': all) or stock_group in "
            "place of product covers many."
        ),
    ] = None,
    json_output: JsonOpt = False,
    full: FullOption = False,
) -> None:
    """Revenue classes of the register's products (own_service, resale, hardware, one_time,
    incentive, manufactured: goods the company makes), for revenue by class, and whether each
    recurs (recurring: true or false; a resold subscription is resale and recurring), for the
    run-rate and retention. Without FILE: list the products waiting for a class, by service type or
    by name without its code. With FILE: store Claude's proposals; nothing is confirmed (the user
    confirms them: `fin review confirm <co> <ids> --products`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = product_classes.list_products(run, company, True)
            rows = slim(rows, *RUN_COLUMNS) if json_output else rows
            if json_output:
                echo_rows(rows, True, product_classes.format_product, "", full)
            else:
                lines = product_classes.by_family(rows, full)
                typer.echo("\n".join(lines if full else brief(lines, "`--full`")))
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidMapping(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise InvalidMapping(f"{file}: expected a JSON list of proposals")
        count = product_classes.propose(run, company, proposals)
        typer.echo(
            f"{count} revenue class proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --products`"
        )

    execute("map products", {"company": company, "file": file, "json": json_output}, body)


@map_app.command("stock")
def map_stock(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(help="JSON list of proposals: {stock_group, class, confidence, reason}."),
    ] = None,
    json_output: JsonOpt = False,
    full: FullOption = False,
) -> None:
    """Inventory classes of the stock summary's groups (the dictionary accounts under
    inventories: raw materials, work-in-progress, finished goods, ...). Without FILE: list the
    groups waiting for a class. With FILE: store Claude's proposals; nothing is confirmed (the
    user confirms them: `fin review confirm <co> <ids> --stock`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = stock_groups.list_groups(run, company, True)
            echo_rows(rows, json_output, stock_groups.format_group, "no stock groups waiting", full)
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise InvalidMapping(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise InvalidMapping(f"{file}: expected a JSON list of proposals")
        count = stock_groups.propose(run, company, proposals)
        typer.echo(
            f"{count} inventory class proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --stock`"
        )

    execute("map stock", {"company": company, "file": file, "json": json_output}, body)

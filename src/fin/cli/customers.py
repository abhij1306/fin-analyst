"""`fin customers duplicates|group|key` (SPEC-22 item 7): fin's duplicate-customer proposals,
Claude's group proposals and the local key of tokens and names. The user decides both with `fin
review ... --merges|--groups` or on the deal page's Mappings tab. The logic is in
`fin.diligence.customer_merges` and `fin.diligence.customer_groups`."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin.audit.errors import CustomerGroupingInvalid
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.diligence import customer_groups, customer_key, customer_merges
from fin.output.as_json import json_option

customers_app = typer.Typer(
    no_args_is_help=True,
    help="Duplicate customers and customer groups: proposed by fin or Claude, decided by the user.",
)
app.add_typer(customers_app, name="customers")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]


@customers_app.command("duplicates")
def duplicates_command(
    company: Company, json_output: Annotated[bool, json_option()] = False
) -> None:
    """Propose merging customers that are one customer under two spellings: the same name once
    case, punctuation and legal-form words (Pvt, Ltd, LLP, ...) are ignored, or the same customer
    id in the register. Only tokens are printed. Nothing merges until the user confirms it
    (`fin review confirm <co> <ids> --merges`)."""

    def body(run: Run) -> None:
        added = customer_merges.find_duplicates(run, company)
        if json_output:
            waiting = len(customer_merges.list_merges(run, company, True))
            step = f"uv run fin review list {company} --merges"
            data = {"proposed": added, "waiting": waiting, "next": step}
            typer.echo(json.dumps(data, default=str))
            return
        for row in added:
            typer.echo(f"proposed: {row['customer']} into {row['into_customer']}: {row['reason']}")
        waiting = len(customer_merges.list_merges(run, company, True))
        typer.echo(
            f"{len(added)} new merge proposals; {waiting} waiting for the user: "
            f"`fin review list {company} --merges`; names: `fin customers key {company}`"
        )

    execute("customers duplicates", {"company": company, "json": json_output}, body)


@customers_app.command("group")
def group_command(
    company: Company,
    file: Annotated[
        Path | None,
        typer.Argument(
            help="JSON list of proposals: {customer, group, confidence, reason, source}."
        ),
    ] = None,
) -> None:
    """Customer groups (a parent and its companies). Without FILE: list every group link. With FILE:
    store Claude's proposals, each a customer token, the parent group as read (masked at once as
    GROUP-0001) or a group token, a confidence, a reason and the source read (E880); nothing is
    confirmed (the user confirms them: `fin review confirm <co> <ids> --groups`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = customer_groups.list_groups(run, company)
            typer.echo("\n".join(map(customer_groups.format_group, rows)) or "no customer groups")
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CustomerGroupingInvalid(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise CustomerGroupingInvalid(f"{file}: expected a JSON list of proposals")
        count = customer_groups.propose(run, company, proposals)
        typer.echo(
            f"{count} customer group proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --groups`"
        )

    execute("customers group", {"company": company, "file": file}, body)


@customers_app.command("key")
def key_command(company: Company) -> None:
    """Write which customer each token stands for, with its register id and proposed merge, to a
    workbook in the data folder for the user to open. Prints only the file path, never a name."""

    def body(run: Run) -> None:
        typer.echo(str(customer_key.write(run, company)))

    execute("customers key", {"company": company}, body)

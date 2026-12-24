"""`fin netdebt` (docs/product.md F4): net debt and debt-like items at each period end
(`fin.diligence.netdebt`, `fin.diligence.netdebt_items`). Claude proposes ledger classes (the user
confirms them in `fin review ... --netdebt`) and debt-like items (the user accepts or rejects them
here). Nothing here changes company data."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.errors import NetDebtClassInvalid
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.diligence import netdebt, netdebt_items
from fin.diligence.engagement import parse_rupees, rupees
from fin.output.as_json import echo, json_option
from fin.output.listed import FullOption, echo_rows
from fin.paths import data_dir
from fin.services import decisions
from fin.services.result import show as show_result

netdebt_app = typer.Typer(
    no_args_is_help=True, help="FDD net debt: cash, debt and debt-like items per period end."
)
item_app = typer.Typer(
    no_args_is_help=True, help="Debt-like items not in a ledger: Claude proposes, the user decides."
)
app.add_typer(netdebt_app, name="netdebt")
netdebt_app.add_typer(item_app, name="item")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]
Ids = Annotated[list[int], typer.Argument(help="Item ids (`fin netdebt item list`).")]
Json = Annotated[bool, json_option("Print JSON.")]


def _rupees(value: str) -> Decimal:
    try:
        return parse_rupees(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@netdebt_app.command("show")
def show(
    company: Company,
    period: Annotated[str | None, typer.Option("--period", help="Only this period.")] = None,
    json_output: Json = False,
) -> None:
    """Net debt at each period end of the latest engagement (views net_debt, net_debt_lines):
    cash, debt and debt-like ledgers from the trial balance, accepted debt-like items, and the
    proposed items shown, not applied. --json in rupees."""

    def body(run: Run) -> None:
        data = netdebt.show(run, company, period)
        echo(data, netdebt.format_show(data), json_output)

    execute("netdebt show", {"company": company, "period": period}, body)


def _unclassified(row: dict[str, Any]) -> str:
    line = f"  {row['ledger']}: {row['account'] or row['group_name'] or 'no account'}, "
    line += rupees(row["balance"])
    if row["proposal_id"] is not None:
        line += f", proposed #{row['proposal_id']} as {row['proposed_class']}"
    return line


@netdebt_app.command("propose")
def propose(
    company: Company,
    file: Annotated[
        Path | None, typer.Argument(help="JSON list of {ledger, class, reason}.")
    ] = None,
    full: FullOption = False,
) -> None:
    """Without FILE: the classes fin set by account, with counts and totals, then the ledgers it
    leaves to be classified (balances debit less credit). With FILE: store
    Claude's class proposals (class: cash, debt, debt_like or none); the user confirms or rejects
    them (`fin review confirm|reject <co> <ids> --netdebt`)."""
    if full and file is not None:
        raise typer.BadParameter("--full lists what is left to classify; leave FILE out")

    def body(run: Run) -> None:
        if file is None:
            typer.echo(
                "\n".join(["set:", *netdebt.format_groups(netdebt.classified(run, company))])
            )
            typer.echo("to classify:")
            rows = netdebt.unclassified(run, company)
            echo_rows(rows, False, _unclassified, "  none: every ledger has a class", full)
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise NetDebtClassInvalid(f"cannot read proposals from {file}: {exc}") from exc
        ids = netdebt.propose(run, company, proposals)
        typer.echo(
            f"{len(ids)} net debt classes proposed for {company} (#{', #'.join(map(str, ids))}); "
            f"the user reviews them: `fin review list {company} --netdebt`"
        )

    execute("netdebt propose", {"company": company, "file": file and str(file)}, body)


@item_app.command("propose")
def item_propose(
    company: Company,
    period: Annotated[str, typer.Option("--period", help="A year of the engagement or its stub.")],
    amount: Annotated[
        Decimal,
        typer.Option(
            "--amount",
            parser=_rupees,
            metavar="RUPEES",
            help="Signed rupees; positive raises net debt.",
        ),
    ],
    description: Annotated[str, typer.Option("--description", help="What the item is.")],
    evidence: Annotated[
        str, typer.Option("--evidence", help="A reference: query, fin output, file + page.")
    ],
) -> None:
    """Propose a debt-like item not in a ledger (an indicative gratuity shortfall, a probable
    contingency, a cut-off item). It counts in net debt only once the user accepts it."""

    def body(run: Run) -> None:
        row = netdebt_items.propose(run, company, period, amount, description, evidence)
        typer.echo(netdebt_items.format_item(row))

    args = {"company": company, "period": period, "amount": str(amount)}
    execute("netdebt item propose", args, body)


@item_app.command("list")
def item_list(
    company: Company,
    status: Annotated[
        str | None, typer.Option("--status", help="proposed, accepted or rejected.")
    ] = None,
    json_output: Json = False,
) -> None:
    """The open engagement's debt-like items."""
    execute(
        "netdebt item list",
        {"company": company, "status": status},
        lambda run: echo_rows(
            netdebt_items.list_items(run, company, status),
            json_output,
            netdebt_items.format_item,
            "no net debt items",
        ),
    )


@item_app.command("accept")
def item_accept(company: Company, ids: Ids) -> None:
    """Accept proposed items: they count in net debt. Only when the user says so."""
    show_result(
        decisions.decide_netdebt_items(
            data_dir(), company, ids, "accepted", via="cli", actor=from_environment()
        )
    )


@item_app.command("reject")
def item_reject(
    company: Company,
    ids: Ids,
    reason: Annotated[str, typer.Option("--reason", help="Why it is rejected.")],
) -> None:
    """Reject proposed items, with the reason. Only when the user says so."""
    show_result(
        decisions.decide_netdebt_items(
            data_dir(),
            company,
            ids,
            "rejected",
            via="cli",
            actor=from_environment(),
            reason=reason,
        )
    )

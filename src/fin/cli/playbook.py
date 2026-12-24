"""`fin playbook list|show|add|propose|confirm|reject|withdraw`: the user's standing decisions
(SPEC-22 section 0). Claude runs `list` before a judgement call; `add` records a decision only in
the user's words; confirm, reject and withdraw only when the user says (`fin.services.playbook`)."""

from pathlib import Path
from typing import Annotated

import typer

from fin import actor
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_optional_company
from fin.output.as_json import echo, json_option
from fin.output.listed import FullOption
from fin.paths import data_dir
from fin.playbook.entries import NewEntry
from fin.services import playbook as services
from fin.services.result import show

playbook_app = typer.Typer(
    no_args_is_help=True,
    help="The user's standing decisions: list, show, add, propose, confirm, reject, withdraw.",
)
app.add_typer(playbook_app, name="playbook")

Ids = Annotated[list[str], typer.Argument(help="Entry ids, e.g. P-001 P-002.")]


@playbook_app.command("list")
def playbook_list(
    company: Annotated[
        str | None,
        typer.Argument(callback=check_optional_company, help="Company (optional)."),
    ] = None,
    topic: Annotated[str | None, typer.Option("--topic", help="Entries of one topic.")] = None,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
    full: FullOption = False,
) -> None:
    """The entries in force for the company (its open engagement's and every company's), the
    proposed ones, the rules they set (--full: every rule and its value), and fin's settings beside
    them. Claude runs it before a judgement call and follows the confirmed entries, naming them."""

    def body(run: Run) -> None:
        data = services.show(run.root, company, topic)
        echo(data, "\n".join(services.format_show(data, full=full)), json_output)

    execute("playbook list", {"company": company, "topic": topic, "json": json_output}, body)


@playbook_app.command("show")
def playbook_show(
    entry: Annotated[str, typer.Argument(help="The entry, e.g. P-003.")],
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
) -> None:
    """One entry of any status: the decision, the user's words, its scope, rule and who decided."""

    def body(run: Run) -> None:
        data = services.entry(run.root, entry)
        lines = [f"{k}: {v}" for k, v in data.items() if v is not None]
        echo(data, "\n".join(lines), json_output)

    execute("playbook show", {"entry": entry, "json": json_output}, body)


@playbook_app.command("add")
def playbook_add(
    words: Annotated[str, typer.Option("--words", help="The user's words, quoted as given.")],
    scope: Annotated[str, typer.Option("--scope", help="all, or a company (its open engagement).")],
    rule: Annotated[str | None, typer.Option("--rule", help="A rule fin reads.")] = None,
    value: Annotated[str | None, typer.Option("--value", help="The rule's value.")] = None,
    decision: Annotated[
        str | None,
        typer.Option(
            "--decision", help="What is decided, one sentence (with --rule: rule = value)."
        ),
    ] = None,
    topic: Annotated[
        str | None,
        typer.Option("--topic", help="sources, revenue, customers, ... (with --rule: other)."),
    ] = None,
    day: Annotated[
        str | None, typer.Option("--date", help="The day the user decided (YYYY-MM-DD).")
    ] = None,
    source: Annotated[
        str | None, typer.Option("--source", help="Where the words come from (default: chat).")
    ] = None,
    replaces: Annotated[
        str | None, typer.Option("--replaces", help="The entry this one replaces.")
    ] = None,
) -> None:
    """Record a decision the user made, in the user's words. Never record one the user did not
    make. An entry it replaces becomes withdrawn. A rule's value needs only --scope, --rule,
    --value and --words."""
    new = NewEntry(decision or "", words, topic or "", scope, rule, value, day, source, replaces)
    show(services.add_entry(data_dir(), new, via="cli", actor=actor.from_environment()))


@playbook_app.command("propose")
def playbook_propose(
    proposals: Annotated[Path, typer.Argument(help="JSON list of entries Claude drew.")],
    document: Annotated[
        Path, typer.Option("--from", help="The user's own document they come from.")
    ],
) -> None:
    """Store entries drawn from the user's own document (a playbook, a policy, a memo) as
    proposed, each with its section or page and the passage as its words; the document is kept
    under playbook/sources/. Only the user confirms them."""
    result = services.propose_entries(
        data_dir(), proposals, document, via="cli", actor=actor.from_environment()
    )
    show(result)


@playbook_app.command("confirm")
def playbook_confirm(ids: Ids) -> None:
    """Confirm proposed entries, when the user says."""
    show(
        services.decide_entries(
            data_dir(), ids, "confirmed", via="cli", actor=actor.from_environment()
        )
    )


@playbook_app.command("reject")
def playbook_reject(ids: Ids) -> None:
    """Reject proposed entries, when the user says; they stay in the file."""
    show(
        services.decide_entries(
            data_dir(), ids, "rejected", via="cli", actor=actor.from_environment()
        )
    )


@playbook_app.command("withdraw")
def playbook_withdraw(
    entry: Annotated[str, typer.Argument(help="The entry, e.g. P-003.")],
    words: Annotated[str, typer.Option("--words", help="The user's words for withdrawing it.")],
) -> None:
    """Withdraw a confirmed entry when the user says; it stays in the file with the user's words.
    A proposed entry is rejected instead."""
    show(
        services.withdraw_entry(data_dir(), entry, words, via="cli", actor=actor.from_environment())
    )

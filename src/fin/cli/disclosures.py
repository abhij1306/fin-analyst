"""`fin disclosures load|list|related` (FDD F5, `fin.disclosures`): Claude's reading of the notes to
accounts and legal and tax notices, the schedules per kind, and the related party links. The
comparison with the books is `fin reconcile <co> rpt_vs_books`; the user confirms links with
`fin review confirm <co> <ids> --related`."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin.audit.errors import RelatedPartyLinkInvalid
from fin.audit.logger import Run, execute
from fin.cli.core import app, check_company
from fin.disclosures import load, related
from fin.disclosures.reading import KINDS
from fin.output.as_json import echo, json_option

disclosures_app = typer.Typer(
    no_args_is_help=True,
    help="Contingencies, commitments, notices and related parties read from the notes (FDD F5).",
)
app.add_typer(disclosures_app, name="disclosures")
CompanyArg = Annotated[
    str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
]
JsonOption = Annotated[bool, json_option("Print JSON.")]


@disclosures_app.command("load")
def load_command(
    company: CompanyArg,
    file: Annotated[Path, typer.Argument(help="The document the reading was read from.")],
    reading: Annotated[
        Path | None,
        typer.Option(
            "--reading",
            help="CSV Claude wrote from the document (file + page). Not needed for a Form 26AS "
            "table (Excel or CSV): fin reads it by its headers.",
        ),
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """Load Claude's reading of notes to accounts or a legal or tax notice: one row per item (kind,
    period, nature, page; counterparty, amount, unit, forum, stage, assessment_year, demand,
    paid_under_protest, relationship, books, ledger, section, quarter, audit_item). A customer or
    vendor name becomes its register token. Loading the same document again replaces its rows.
    Whether a Claude-read item is trusted is the user's decision."""
    if not file.is_file() or (reading is not None and not reading.is_file()):
        raise typer.BadParameter("the document and the reading must be files that exist")

    def body(run: Run) -> None:
        rows = load.load(run, company, file, reading)
        text = (
            load.format_tds(load.tds_credits(run, company))
            if reading is None
            else "\n".join([load.format_schedules(rows), *load.uncompared(rows)])
        )
        echo(rows, text, json_output)

    execute("disclosures load", {"company": company, "file": file, "reading": reading}, body)


@disclosures_app.command("list")
def list_command(
    company: CompanyArg,
    kind: Annotated[
        str | None, typer.Option("--kind", help="Only this schedule: " + ", ".join(KINDS) + ".")
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """The schedules: every item read for the open engagement, by kind, with its file and page;
    then the Form 26AS credits per period against the confirmed TDS ledgers."""
    if kind is not None and kind not in KINDS:
        raise typer.BadParameter(f"use one of: {', '.join(KINDS)}")

    def body(run: Run) -> None:
        rows = load.list_disclosures(run, company, kind)
        text = load.format_schedules(rows)
        if not json_output and kind in (None, "tds_credit"):
            tds = load.format_tds(load.tds_credits(run, company))
            text += f"\n{tds}" if tds else ""
        echo(rows, text, json_output)

    execute("disclosures list", {"company": company, "kind": kind}, body)


@disclosures_app.command("related")
def related_command(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(
            help="JSON list of link proposals: {party, kind, target, confidence, reason}."
        ),
    ] = None,
    json_output: JsonOption = False,
) -> None:
    """Related parties and what each is in the books: fin's matches and the links
    the user confirmed. With FILE: store Claude's link proposals (kind customer, vendor or ledger);
    nothing is confirmed (the user confirms them: `fin review confirm <co> <ids> --related`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = related.parties(run, company)
            text = "\n".join(map(related.format_party, rows)) or "no related parties"
            return echo(rows, text, json_output)
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RelatedPartyLinkInvalid(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise RelatedPartyLinkInvalid(f"{file}: expected a JSON list of proposals")
        count = related.propose(run, company, proposals)
        typer.echo(
            f"{count} related party link proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --related`"
        )

    execute("disclosures related", {"company": company, "file": file}, body)

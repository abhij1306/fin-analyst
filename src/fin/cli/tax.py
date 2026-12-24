"""`fin map tax`: tax ledger classes (docs/product.md F6). Review is `fin review list|confirm|reject
--tax` (`fin.map.commands`); the logic is in `fin.fdd.tax_ledgers`."""

import json
from pathlib import Path
from typing import Annotated

import typer

from fin.audit.errors import TaxLedgerInvalid
from fin.audit.logger import Run, execute
from fin.fdd import tax_ledgers
from fin.map.commands import CompanyArg, map_app
from fin.output.as_json import json_option, print_json
from fin.output.listed import FullOption, brief, capped, echo_rows, slim


@map_app.command("tax")
def map_tax(
    company: CompanyArg,
    file: Annotated[
        Path | None,
        typer.Argument(help="JSON list of proposals: {ledger, class, confidence, reason}."),
    ] = None,
    json_output: Annotated[bool, json_option("Print the lists as JSON (without FILE).")] = False,
    full: FullOption = False,
) -> None:
    """Tax ledger classes: gst_output, gst_input, gst_settlement, rcm, tds, income_tax, mat_credit.
    Without FILE: list the tax ledgers proposed or confirmed and the trial balance ledgers with
    no class whose name or group speaks of a tax (--full: every ledger). With FILE: store Claude's
    proposals; nothing is confirmed (the user confirms: `fin review confirm <co> <ids> --tax`)."""

    def body(run: Run) -> None:
        if file is None:
            rows = tax_ledgers.list_rows(run, company)
            rest, parties = tax_ledgers.unclassified(run, company, full)
            if json_output:
                lists = {"tax_ledgers": slim(rows, "run_id", "changed_at"), "unclassified": rest}
                print_json(lists if full else capped(lists))
                return
            echo_rows(rows, False, tax_ledgers.format_row, "no tax ledgers yet", full)
            near = rest if full else [row for row in rest if tax_ledgers.may_be_tax(row)]
            left = len(rest) - len(near) + parties
            others = f"; {left} others name no tax (`--full` lists them)" if left else ""
            typer.echo(f"{len(near)} trial balance ledgers with no tax class{others}")
            lines = tax_ledgers.by_group(near)
            if lines:
                text = lines if full else brief(lines, "`--full` prints every group")
                typer.echo("\n".join(text))
            return
        try:
            proposals = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TaxLedgerInvalid(f"cannot read proposals from {file}: {exc}") from exc
        if not isinstance(proposals, list):
            raise TaxLedgerInvalid(f"{file}: expected a JSON list of proposals")
        count = tax_ledgers.propose(run, company, proposals)
        typer.echo(
            f"{count} tax ledger proposals stored for {company}; the user reviews them: "
            f"`fin review list {company} --tax`"
        )

    execute("map tax", {"company": company, "file": file, "json": json_output}, body)

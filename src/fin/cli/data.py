"""`fin sql`, `fin audit`, `fin delete`, `fin restore`, `fin update` and `fin report`."""

from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.errors import EXIT_FAILURES, GuardBlocked
from fin.audit.logger import Run, execute
from fin.audit.trace import (
    company_history,
    fact_trace,
    format_fact_trace,
    format_history,
    format_metric_trace,
    latest,
    metric_trace,
)
from fin.cli.core import app, check_company, check_scope
from fin.delete import check_typed, delete_company
from fin.output.as_json import echo, json_option, print_json
from fin.output.listed import FullOption, cut_note, fitting
from fin.output.table import table
from fin.paths import data_dir
from fin.query.run import query, to_json_rows
from fin.query.write import write_sql
from fin.report.make import make
from fin.restore import backups, restore
from fin.services import system
from fin.services.result import show

LEFT_OUT = "aggregate in the SQL, or `--limit 0` prints every row"


def _limited(result: dict[str, Any], limit: int | None) -> tuple[dict[str, Any], list[str]]:
    """The result with its first `limit` rows (0 for every row; those that fit a chat unless
    given), a note when it has more, and its text. What the table says of every row is true of the
    rows left out too."""
    rows, count = result["rows"], result["row_count"]
    head, body, files = table(rows)
    shown = fitting(body) if limit is None else limit or count
    if count > shown:
        files = table(rows[:shown])[2]
        result = {**result, "note": cut_note(shown, count, LEFT_OUT), "rows": rows[:shown]}
    return result, _answer(result, [*(head if body else []), *body[:shown], *files])


def _answer(result: dict[str, Any], shown: list[str]) -> list[str]:
    """How many rows a SELECT gives, the compact table, the evidence page and the flags."""
    lines = [result.get("note") or f"{result['row_count']} rows", *shown]
    if "evidence_path" in result:
        lines.append(f"evidence: {result['evidence_path']}")
    if "rows_without_source" in result:
        lines.append(f"rows without a source: {result['rows_without_source']}")
    return lines + [f"flag: {flag}" for flag in result.get("flags", [])]


@app.command("sql")
def sql_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    sql: Annotated[str, typer.Option("--sql", help="One SELECT, or with --write the change.")],
    question: Annotated[
        str | None, typer.Option("--question", help="The question in words (recorded).")
    ] = None,
    evidence: Annotated[
        bool,
        typer.Option("--evidence", help="Also write evidence/<query_id>.html with every source."),
    ] = False,
    write: Annotated[
        bool, typer.Option("--write", help="Change data the user asked to change (backup + log).")
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option("--limit", min=0, help="Rows to print (default: what fits; 0: every row)."),
    ] = None,
    json_output: Annotated[bool, json_option("Print JSON, with exact values.")] = False,
) -> None:
    """Read: run one SELECT and print its rows as a compact table (an empty cell is a missing
    value), with each row's source when the result has fact_ids (every line of a summed value),
    fact_id or raw_id. The first line says how many rows there are and how many are printed; the
    flags name each held document that covers a period of the answer. --evidence writes a page
    showing the source of every fact (a missing source is flagged, E604, exit 1). Anything but
    one SELECT is rejected (E502) unless --write is given. With --write: back up the company
    database, run the SQL in one transaction, and log the statement, rows affected and backup
    (always JSON)."""

    if write and limit is not None:
        raise typer.BadParameter("--limit applies to a SELECT, not to --write")

    def body(run: Run) -> None:
        if write:
            print_json(write_sql(run, company, sql, question))
        else:
            result, lines = _limited(query(run, company, question, sql, evidence), limit)
            exact = {**result, "rows": to_json_rows(result["rows"])} if json_output else None
            echo(exact, lines, json_output)
        if run.failed:
            run.exit_code = EXIT_FAILURES

    args = {"company": company, "sql": sql, "question": question, "evidence": evidence}
    execute("sql", args | {"write": write}, body)


@app.command("audit")
def audit_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    metric: Annotated[
        str | None, typer.Argument(help="Metric to trace, e.g. current_ratio.")
    ] = None,
    fiscal_year: Annotated[
        str | None, typer.Argument(help="Period: a fiscal year (FY25) or a quarter (FY26-Q1).")
    ] = None,
    fact: Annotated[int | None, typer.Option("--fact", help="Trace one fact_id.")] = None,
    json_output: Annotated[bool, json_option("Print JSON.")] = False,
    full: FullOption = False,
) -> None:
    """Trace a figure to its file and cell or page (`--fact ID`, or METRIC FISCAL_YEAR), or with
    neither, list the company's history: ingests, reviews, queries, writes, reports, failures (the
    latest of each and how many there are; --full lists every one)."""

    if (metric is None) != (fiscal_year is None):
        raise typer.BadParameter("give both METRIC and FISCAL_YEAR, or neither")

    def body(run: Run) -> None:
        if fact is not None:
            result, text = fact_trace(run.root, company, fact), format_fact_trace
        elif metric is not None and fiscal_year is not None:
            result, text = (
                metric_trace(run.root, company, metric, fiscal_year),
                format_metric_trace,
            )
        else:
            history = company_history(run.root, company)
            result, text = history if full else latest(history), format_history
        echo(result, text(result), json_output)

    execute(
        "audit",
        {"company": company, "metric": metric, "fiscal_year": fiscal_year, "fact": fact},
        body,
    )


@app.command("delete")
def delete_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    yes: Annotated[
        bool, typer.Option("--yes", help="Skip the typed confirmation (when the user asked).")
    ] = False,
) -> None:
    """Delete a company's database and files after backing them up to backups/<run_id>/. The audit
    trail stays. Asks you to type the company name unless --yes is given."""

    def body(run: Run) -> None:
        if not yes:
            try:
                typed = typer.prompt(
                    f"This deletes all data of {company}. Type its name to confirm"
                )
            except typer.Abort as exc:
                raise GuardBlocked("not confirmed; nothing deleted (use --yes to skip)") from exc
            check_typed(company, typed)
        print_json(delete_company(run, company, actor=from_environment()))

    execute("delete", {"company": company, "yes": yes}, body)


@app.command("restore")
def restore_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    run_id: Annotated[
        str | None, typer.Argument(help="The backup to go back to; without it, they are listed.")
    ] = None,
    json_output: Annotated[bool, json_option()] = False,
) -> None:
    """Go back to a backup: with no run_id, list the company's backups and the command each was made
    before; with one, put the database back as it was before that command. The user decides."""

    def body(run: Run) -> None:
        if run_id is None:
            found = backups(run.root, company)
            lines = [f"{b['run_id']}  {b['when']}  before `{b['before']}`" for b in found]
            echo(found, lines or f"no backup of {company}", json_output)
            return
        lines = restore(run, company, run_id)
        echo({"company": company, "restored": run_id, "lines": lines}, lines, json_output)

    execute("restore", {"company": company, "backup": run_id, "json": json_output}, body)


@app.command("update")
def update_command() -> None:
    """Update fin: back up databases, git pull, uv sync, refresh the views, run fin doctor."""

    show(system.update_fin(data_dir(), via="cli", actor=from_environment()))


@app.command("report")
def report_command(
    company: Annotated[
        str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")
    ],
    scope: Annotated[
        str | None,
        typer.Option("--scope", callback=check_scope, help="standalone or consolidated."),
    ] = None,
    peers: Annotated[
        str | None,
        typer.Option(
            "--peers",
            help="Other companies to compare with, comma-separated (e.g. bluepeak,tarang): a "
            "table of key metrics for the latest fiscal year all of them have.",
        ),
    ] = None,
    drafts: Annotated[
        bool, typer.Option("--drafts", help="Include draft findings (marked a draft copy).")
    ] = False,
    facts: Annotated[
        bool,
        typer.Option("--facts", help="Print the facts for the narrative again, once it has text."),
    ] = False,
) -> None:
    """The findings document: report.html (open it in a browser) and report.md (the same), in
    reports/<company>/<scope>/, from the financial statements and, with an engagement, the
    diligence data. The first run also writes narrative.md and prints each section's facts to
    write it from (fill it with /report, then run this again); a narrative with
    hand-typed numbers (E602) or judging language (E972) is refused."""
    peer_list = [check_company(p.strip()) for p in peers.split(",") if p.strip()] if peers else None

    def body(run: Run) -> None:
        print_json(make(run, company, scope, peer_list, drafts, facts))

    args = {"company": company, "scope": scope, "peers": peer_list, "drafts": drafts}
    execute("report", args, body)

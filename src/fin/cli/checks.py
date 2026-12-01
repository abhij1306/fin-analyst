"""`fin check propose|confirm|reject|withdraw|list|show`: saved checks (SPEC-23, `fin.checks`).

Claude writes a check as SQL over the loaded views and proposes it; fin runs it once, read-only,
and stores it proposed with what it returned; only the user confirms or rejects it, and only the
user withdraws a confirmed one. A confirmed
flag check runs in `fin forensic run` as test `check:<name>`, a compare check in `fin reconcile`;
their lines are raised with `fin query raise --flags|--items`. Differences are queried, never
fixed."""

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.errors import SavedCheckInvalid
from fin.audit.logger import Run, execute
from fin.checks import decide, list_checks, propose, show, withdraw
from fin.cli.core import app, check_company
from fin.output.as_json import json_option

check_app = typer.Typer(
    no_args_is_help=True,
    help="Saved checks: Claude proposes SQL that flags or compares, the user confirms or rejects.",
)
app.add_typer(check_app, name="check")

CompanyArg = Annotated[str, typer.Argument(callback=check_company, help="Company, e.g. kestrel.")]
NameArg = Annotated[str, typer.Argument(help="The check's name, e.g. dispatch_vs_sales.")]
JsonOption = Annotated[bool, json_option("Print JSON.")]
SqlFile = Annotated[Path | None, typer.Option(help="A file holding one SELECT.")]


def _text(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SavedCheckInvalid(f"cannot read {path}: {exc}") from exc


def check_lines(check: dict[str, Any]) -> list[str]:
    """A check in words: name, form, status and who, what it runs, and its preview counts."""
    where = "every company" if check["shared"] else "this company"
    preview = check["preview"]
    head = (
        f"{check['test']} ({check['form']}, for {where}): {check['status']} by "
        f"{check['actor_label']} - {check['definition']}"
    )
    if check["form"] == "flags":
        periods = ", ".join(preview.get("periods", []))
        now = f"  {preview.get('count', 0)} rows when proposed ({periods})"
    else:
        now = (
            f"  key {check['key_column']}, tolerance {check['tolerance']}: "
            f"{preview.get('count', 0)} lines when proposed, {preview.get('differences', 0)} differ"
        )
    return [head, now]


def _echo(data: Any, lines: list[str], json_output: bool) -> None:
    typer.echo(json.dumps(data, indent=2, default=str) if json_output else "\n".join(lines))


@check_app.command("propose")
def check_propose(
    company: CompanyArg,
    name: NameArg,
    definition: Annotated[
        str, typer.Option("--definition", help="What it flags or compares, in words.")
    ],
    sql: SqlFile = None,
    left: SqlFile = None,
    right: SqlFile = None,
    key: Annotated[
        str | None, typer.Option("--key", help="Compare: the column both SELECTs share.")
    ] = None,
    tolerance: Annotated[
        str | None, typer.Option("--tolerance", help="Compare: rupees within which sides match.")
    ] = None,
    every_company: Annotated[
        bool, typer.Option("--all", help="Save it for every company (previewed on this one).")
    ] = False,
    json_output: JsonOption = False,
) -> None:
    """Propose a check: --sql (one SELECT whose rows are flags: period, description, source or
    file_id, amount) or --left and --right (two SELECTs of period, the --key column and amount)
    with --key and --tolerance. fin runs it once, read-only, and stores it proposed with what it
    returned; it runs only once the user confirms it (`fin check confirm`)."""

    def body(run: Run) -> None:
        form = "compare" if left is not None or right is not None else "flags"
        found = propose(run, company, name, form=form, definition=definition, sql=_text(sql),
                        left=_text(left), right=_text(right), key=key, tolerance=tolerance,
                        every_company=every_company, actor=from_environment())  # fmt: skip
        _echo(found, [*check_lines(found), f"next: {found['next']}"], json_output)

    args = {"company": company, "name": name, "definition": definition, "all": every_company}
    execute("check propose", args | {"key": key, "tolerance": tolerance}, body)


def _decide(command: str, company: str, name: str, target: str, json_output: bool) -> None:
    def body(run: Run) -> None:
        found = decide(run, company, name, target, actor=from_environment())
        _echo(found, check_lines(found), json_output)

    execute(command, {"company": company, "name": name, "json": json_output}, body)


@check_app.command("confirm")
def check_confirm(company: CompanyArg, name: NameArg, json_output: JsonOption = False) -> None:
    """Confirm a proposed check, when the user says so: from now on `fin forensic run` (a flag
    check) or `fin reconcile` (a compare check) runs it."""
    _decide("check confirm", company, name, "confirmed", json_output)


@check_app.command("reject")
def check_reject(company: CompanyArg, name: NameArg, json_output: JsonOption = False) -> None:
    """Reject a proposed check, when the user says so. It stays listed with its run."""
    _decide("check reject", company, name, "rejected", json_output)


@check_app.command("withdraw")
def check_withdraw(company: CompanyArg, name: NameArg, json_output: JsonOption = False) -> None:
    """Withdraw a confirmed check, when the user says so: it no longer runs in `fin forensic run`
    or `fin reconcile`. It stays listed, withdrawn, with who withdrew it; its name stays used."""

    def body(run: Run) -> None:
        found = withdraw(run, company, name, actor=from_environment())
        _echo(found, check_lines(found), json_output)

    execute("check withdraw", {"company": company, "name": name, "json": json_output}, body)


@check_app.command("list")
def check_list(company: CompanyArg, json_output: JsonOption = False) -> None:
    """The company's saved checks and those for every company, with status and who decided."""

    def body(run: Run) -> None:
        found = list_checks(run.root, company)
        lines = [line for check in found for line in check_lines(check)] or ["no saved checks"]
        _echo(found, lines, json_output)

    execute("check list", {"company": company, "json": json_output}, body)


@check_app.command("show")
def check_show(company: CompanyArg, name: NameArg, json_output: JsonOption = False) -> None:
    """One check: its SQL, its hash and what it returned when it was proposed."""

    def body(run: Run) -> None:
        found = show(run.root, company, name)
        texts = [found[k] for k in ("sql_text", "left_sql", "right_sql") if found[k]]
        lines = [*check_lines(found), f"  sha256 {found['sha256']}", *texts]
        lines.append(json.dumps(found["preview"], indent=2))
        _echo(found, lines, json_output)

    execute("check show", {"company": company, "name": name, "json": json_output}, body)

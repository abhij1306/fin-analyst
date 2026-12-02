"""`fin document list|basis|delete|sources|delete-source|delete-table`: the Files screen's
documents, diligence source files and plain table loads (docs/product.md, SPEC-03) from the command
line."""

import json
from enum import StrEnum
from typing import Annotated

import typer

from fin.actor import from_environment
from fin.audit.logger import Run, execute
from fin.basis import document_list, format_document
from fin.cli.core import app, check_company
from fin.diligence.remove import format_source, list_sources
from fin.output.as_json import json_option
from fin.paths import data_dir
from fin.services.files import (
    delete_documents,
    delete_source_files,
    delete_table_loads,
    set_document_basis,
)
from fin.services.result import show

document_app = typer.Typer(
    no_args_is_help=True,
    help="Documents and source files of a company: list them, say whether a document is "
    "audited, delete one.",
)
app.add_typer(document_app, name="document")

Company = Annotated[str, typer.Argument(callback=check_company, help="Company name, e.g. kestrel.")]
Ids = Annotated[list[int], typer.Argument(help="Document ids (doc_id) from `fin document list`.")]


class BasisChoice(StrEnum):
    audited = "audited"
    provisional = "provisional"


@document_app.command("list")
def document_list_command(
    company: Company, json_output: Annotated[bool, json_option()] = False
) -> None:
    """Each document: its basis (audited or provisional) and whether it feeds the current figures
    (an audited document's figure is current before a provisional one's)."""

    def body(run: Run) -> None:
        docs = document_list(run.root, company)
        run.event("documents", f"listed {len(docs)} documents of {company}")
        if json_output:
            typer.echo(json.dumps(docs, default=str))
            return
        for doc in docs:
            typer.echo(format_document(doc))
        if not docs:
            typer.echo(f"{company}: no documents")

    execute("document list", {"company": company, "json": json_output}, body)


@document_app.command("basis")
def document_basis(
    company: Company,
    basis: Annotated[BasisChoice, typer.Argument(help="audited or provisional.")],
    ids: Ids,
) -> None:
    """Record that documents are audited or provisional, as the user says. An audited document's
    figures are current before a provisional one's for the same period and scope."""

    actor = from_environment()
    show(set_document_basis(data_dir(), company, ids, basis=basis.value, via="cli", actor=actor))


@document_app.command("delete")
def document_delete(company: Company, ids: Ids) -> None:
    """Delete documents with all their versions: their rows, archived original, notes, a reading
    no other document uses and the inbox copy, after backing them up to backups/<run_id>/."""

    show(delete_documents(data_dir(), company, ids, via="cli", actor=from_environment()))


@document_app.command("sources")
def document_sources(company: Company, json_output: Annotated[bool, json_option()] = False) -> None:
    """The latest engagement's diligence source files: kind, period, status, the column profile
    each was read with and its sha256 (`fin profile show <sha256>` gives that text), and where
    its unit came from."""

    def body(run: Run) -> None:
        rows = list_sources(run.root, company)
        run.event("documents", f"listed {len(rows)} source files of {company}")
        if json_output:
            typer.echo(json.dumps(rows, default=str))
            return
        for row in rows:
            typer.echo(format_source(row))
        if not rows:
            typer.echo(f"{company}: no source files in its latest engagement")

    execute("document sources", {"company": company, "json": json_output}, body)


@document_app.command("delete-source")
def document_delete_source(
    company: Company,
    ids: Annotated[
        list[int], typer.Argument(help="Source file ids (file_id) from fin document sources.")
    ],
) -> None:
    """Delete diligence source files loaded by mistake: their rows and findings, their archived
    copy, after backing them up to backups/<run_id>/. A file one of them superseded is current
    again."""

    show(delete_source_files(data_dir(), company, ids, via="cli", actor=from_environment()))


@document_app.command("delete-table")
def document_delete_table(
    company: Company,
    ids: Annotated[list[int], typer.Argument(help="Table load ids from fin status.")],
) -> None:
    """Delete plain table loads (`fin ingest --kind table`) made by mistake: their tables and
    archived copy, after backing them up to backups/<run_id>/."""

    show(delete_table_loads(data_dir(), company, ids, via="cli", actor=from_environment()))

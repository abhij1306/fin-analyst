"""A company's files (docs/product.md, SPEC-03): state a document's basis, and delete a document,
a diligence source file, an operating figures load or a table load."""

from pathlib import Path

from fin.audit.logger import Run
from fin.basis import Basis, set_basis
from fin.diligence.remove import delete_source
from fin.documents import delete_document
from fin.figures.remove import delete_figures
from fin.plain.remove import delete_table
from fin.services.result import ActionResult, perform


def set_document_basis(
    root: Path, company: str, ids: list[int], *, basis: Basis, via: str, actor: str
) -> ActionResult:
    """Record that documents are audited or provisional, as the user says (`fin.basis`)."""

    def body(run: Run) -> list[str]:
        return set_basis(run, company, ids, basis, actor)

    args = {"company": company, "ids": ids, "basis": basis, "via": via, "actor": actor}
    return perform(root, "document basis", args, body)


def delete_documents(
    root: Path, company: str, ids: list[int], *, via: str, actor: str
) -> ActionResult:
    """Delete documents with all their versions, backed up first (`fin.documents`)."""

    def body(run: Run) -> list[str]:
        return [line for doc_id in ids for line in delete_document(run, company, doc_id)]

    args = {"company": company, "ids": ids, "via": via, "actor": actor}
    return perform(root, "document delete", args, body)


def delete_source_files(
    root: Path, company: str, ids: list[int], *, via: str, actor: str
) -> ActionResult:
    """Delete diligence source files loaded by mistake, backed up first (`fin.diligence.remove`)."""

    def body(run: Run) -> list[str]:
        return [line for file_id in ids for line in delete_source(run, company, file_id)]

    args = {"company": company, "ids": ids, "via": via, "actor": actor}
    return perform(root, "document delete-source", args, body)


def delete_figure_loads(
    root: Path, company: str, ids: list[int], *, via: str, actor: str
) -> ActionResult:
    """Delete operating figures loads made by mistake, backed up first (`fin.figures.remove`)."""

    def body(run: Run) -> list[str]:
        return [line for file_id in ids for line in delete_figures(run, company, file_id)]

    args = {"company": company, "ids": ids, "via": via, "actor": actor}
    return perform(root, "figures delete", args, body)


def delete_table_loads(
    root: Path, company: str, ids: list[int], *, via: str, actor: str
) -> ActionResult:
    """Delete plain table loads made by mistake, backed up first (`fin.plain.remove`)."""

    def body(run: Run) -> list[str]:
        return [line for file_id in ids for line in delete_table(run, company, file_id)]

    args = {"company": company, "ids": ids, "via": via, "actor": actor}
    return perform(root, "document delete-table", args, body)

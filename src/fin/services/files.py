"""Files and companies in the UI (`fin.ui`, docs/product.md, SPEC-03): upload into the company's
inbox folder (a reading .csv into review/<company>/, where Load as finds it), create a company,
delete a document, a diligence source file, an operating figures load or a table load."""

from pathlib import Path
from typing import BinaryIO, cast

from fin.audit.errors import UiActionInvalid
from fin.audit.logger import Run
from fin.basis import Basis, set_basis
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.delete import check_typed, delete_company
from fin.diligence.remove import delete_source
from fin.documents import delete_document
from fin.figures.remove import delete_figures
from fin.paths import COMPANY_NAME, company_db_path, inbox_dir, review_dir
from fin.plain.remove import delete_table
from fin.services.result import ActionResult, perform
from fin.status import companies
from fin.uploads import SUFFIXES, checked, safe_name, write_checked

READING = ".csv"
MAX_CODE = 40
MAX_NAME = 120


def upload(
    root: Path, company: str, files: list[tuple[str, BinaryIO]], *, via: str, actor: str
) -> ActionResult:
    """Put files into the company's inbox folder, and a reading (.csv) into review/<company>/.
    Nothing is loaded until Ingest or Load as runs. E008 refuses all and writes none."""
    csvs = [f for f in files if f[0].lower().endswith(READING)]
    documents = [f for f in files if not f[0].lower().endswith(READING)]

    def body(run: Run) -> list[str]:
        for raw, _ in files:
            safe_name(raw, (*SUFFIXES, READING))
        if not files:
            raise UiActionInvalid("choose at least one file")
        groups = [
            (checked(folder, sent, suffixes), what)
            for folder, sent, suffixes, what in (
                (inbox_dir(root, company), documents, SUFFIXES, f"is waiting in inbox/{company}/"),
                (review_dir(root, company), csvs, (READING,),
                 f"is in review/{company}/ as a reading for Load as"),
            )
            if sent
        ]  # fmt: skip
        said: list[str] = []
        for pairs, what in groups:
            for name in write_checked(pairs):
                run.event("ui upload", f"saved {name}: {what}", file=f"{company}/{name}")
                said.append(f"{name} {what}")
        return [*said, *(["Nothing is loaded yet: press Ingest."] if documents else [])]

    args = {"company": company, "files": [n for n, _ in files], "via": via, "actor": actor}
    return perform(root, "ui upload", args, body)


def create_company(root: Path, code: str, name: str, *, via: str, actor: str) -> ActionResult:
    """Make the company's database and inbox folder and store its name. E008 (no run) for a code
    that is not lower-case letters, digits, - and _, a code in use, or an empty name."""
    code, name = code.strip(), " ".join(name.split())
    if not COMPANY_NAME.match(code) or len(code) > MAX_CODE:
        raise UiActionInvalid(
            f"{code!r} is not a short code: use lower-case letters, digits, - and _ "
            f"(at most {MAX_CODE}), starting with a letter or digit"
        )
    if not name or len(name) > MAX_NAME:
        raise UiActionInvalid(f"give the company's name (at most {MAX_NAME} characters)")
    if code in companies(root):
        raise UiActionInvalid(f"there is a company {code} already; choose another short code")

    def body(run: Run) -> list[str]:
        path = company_db_path(run.root, code)
        ensure_database(path, "company")
        with connect(path, write=True) as con:
            con.execute(
                "INSERT INTO company_profile VALUES (?, ?, ?, ?)",
                [code, name, utcnow(), run.run_id],
            )
        inbox_dir(run.root, code).mkdir(parents=True, exist_ok=True)
        run.event("company", f"created {code}: {name}")
        return [f"created {name} as {code}", f"its files go in inbox/{code}/: upload them here"]

    args = {"code": code, "name": name, "via": via, "actor": actor}
    return perform(root, "company create", args, body)


def remove_company(root: Path, company: str, typed: str, *, via: str, actor: str) -> ActionResult:
    """Delete the company's database and files when `typed` is its name (E701 otherwise), backed
    up to backups/<run_id>/ first (`fin.delete`, as `fin delete` does). The audit trail stays."""

    def body(run: Run) -> list[str]:
        check_typed(company, typed)
        done = delete_company(run, company, actor=actor)
        removed = cast(list[str], done["files_removed"])
        return [
            f"deleted {company}: {len(removed)} paths removed",
            f"everything was backed up to {done['backup_path']}/ first",
        ]

    args = {"company": company, "via": via, "actor": actor}
    return perform(root, "delete", args, body)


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

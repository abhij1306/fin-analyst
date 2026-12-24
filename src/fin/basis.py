"""Whether a document is audited or provisional, and which document feeds each current figure.

Owner decision 10 (2026-11-30, docs/decisions/README.md): when a provisional and an audited
document cover the same period and scope, the audited one is current, whatever the order they were
loaded in; `fin document list` shows per document whether it is current.

At ingest fin proposes a basis from the file and records where the proposal came from: a file name
or a statement sheet's title that says provisional, unaudited, draft or management accounts is
provisional; a PDF with an auditor's report is audited, and so is a file whose name, title, cover or
sign-off says audited, "as per our report" or gives a UDIN.
With no such sign the basis is not stated: fin does not guess. The user sets or changes it (`fin
document basis`).
The statement of an audited document is used before any other's (view `statement_documents`).
"""

import re
from pathlib import Path
from typing import Any, Literal

import duckdb

from fin.actor import decided_by, is_ai
from fin.audit.errors import DependencyMissing
from fin.audit.logger import Run
from fin.backup import backup
from fin.db.conn import connect, transaction
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.findings import recheck_held
from fin.paths import company_db_path

Basis = Literal["audited", "provisional"]
_PROVISIONAL = re.compile(
    r"\b(?:un\s?audited|not (?:yet )?(?:been )?audited|provisional|draft|management accounts?"
    r"|mis)\b",
    re.I,
)
_AUDITED = re.compile(
    r"\baudited\b|\budin\b\W*\d|\bas per our (?:attached )?(?:audit )?report\b", re.I
)
AUDITOR_REPORT = "auditor_report"

DOCUMENTS = """
SELECT d.doc_id, d.file_name, d.version, d.fiscal_year, d.scope, d.status, d.basis,
    d.basis_source, coalesce(c.figures, 0) AS figures,
    coalesce(c.current_figures, 0) AS current_figures, coalesce(c.current_from, []) AS current_from
FROM documents d LEFT JOIN document_currency c USING (doc_id)
WHERE d.status <> 'superseded'
ORDER BY d.doc_id
"""


def propose(
    file_name: str, sections: list[str], titles: list[tuple[str, str]]
) -> tuple[Basis | None, str | None]:
    """(basis, where the proposal came from) from the file's name, the sections fin wrote from
    it (a PDF's auditor's report) and its sheets' titles, cover and sign-off ((sheet, text));
    (None, None) when the file says neither."""
    texts = [("the file name", Path(file_name).stem)]
    texts += [(f"sheet {sheet!r}", text) for sheet, text in titles]
    words = [(where, re.sub(r"[_.\-]+", " ", text)) for where, text in texts]
    provisional = _says(_PROVISIONAL, words)
    if provisional is not None:
        return "provisional", provisional
    if AUDITOR_REPORT in sections:
        return "audited", "proposed by fin: the PDF has an auditor's report"
    audited = _says(_AUDITED, words)
    return ("audited", audited) if audited is not None else (None, None)


def _says(pattern: re.Pattern[str], words: list[tuple[str, str]]) -> str | None:
    """Where the first of `words` that has the pattern says it."""
    for where, text in words:
        found = pattern.search(text)
        if found is not None:
            return f"proposed by fin: {where} says {found.group(0)!r}"
    return None


def carry_basis(con: duckdb.DuckDBPyConnection, doc_id: int, sha256: str) -> str:
    """A new version of a file keeps the basis its latest version had (the same bytes). Returns
    the document's basis as `basis_text` words it, for the ingest outcome."""
    con.execute(
        "UPDATE documents SET basis = p.basis, basis_source = p.basis_source FROM ("
        "SELECT basis, basis_source FROM documents WHERE sha256 = ? AND doc_id <> ? "
        "AND basis IS NOT NULL ORDER BY version DESC LIMIT 1) p WHERE documents.doc_id = ?",
        [sha256, doc_id, doc_id],
    )
    [(basis, source)] = con.execute(
        "SELECT basis, basis_source FROM documents WHERE doc_id = ?", [doc_id]
    ).fetchall()
    return basis_text({"basis": basis, "basis_source": source})


def basis_text(doc: dict[str, Any]) -> str:
    """'audited (proposed by fin: ...)', or that it is not stated."""
    if doc["basis"] is None:
        return "basis not stated (audited or provisional)"
    return f"{doc['basis']} ({doc['basis_source']})"


def currency_text(doc: dict[str, Any]) -> str:
    """Whether the document feeds the current figures: all, some (and which documents feed the
    rest) or none."""
    others = ", ".join(doc["current_from"])
    if doc["status"] == "held":
        return "not current: held until its findings are accepted or fixed"
    if doc["figures"] == 0:
        return "no mapped figures"
    if doc["current_figures"] == doc["figures"]:
        return f"current: all {doc['figures']} figures"
    if doc["current_figures"] == 0:
        return f"not current: its figures come from {others or 'figures the user stated'}"
    rest = others or "figures the user stated"
    return f"current for {doc['current_figures']} of {doc['figures']} figures; the rest from {rest}"


def document_list(root: Path, company: str) -> list[dict[str, Any]]:
    """Each document's current version: its basis and whether it is current."""
    path = company_db_path(root, company)
    if not path.is_file():
        return []
    ensure_database(path, "company")
    with connect(path) as con:
        return fetch_dicts(con, DOCUMENTS)


def format_document(doc: dict[str, Any]) -> str:
    return (
        f"doc_id {doc['doc_id']} {doc['file_name']} v{doc['version']} {doc['fiscal_year']} "
        f"{doc['scope']} {doc['status']}: {basis_text(doc)}; {currency_text(doc)}"
    )


def set_basis(run: Run, company: str, ids: list[int], basis: Basis, actor: str) -> list[str]:
    """Record that the documents are audited or provisional, as the user says, and check the held
    documents again, and the loaded ones with an open unit difference (an audited one is not held
    by one that is not); backed up and logged. E001 for a company or document that does not exist
    (nothing changed)."""
    path = company_db_path(run.root, company)
    if not path.is_file():
        raise DependencyMissing(f"no database for company {company!r}; nothing changed")
    ensure_database(path, "company")
    with connect(path) as con:
        known = {d for (d,) in con.execute("SELECT doc_id FROM documents").fetchall()}
    unknown = [doc_id for doc_id in ids if doc_id not in known]
    if unknown:
        raise DependencyMissing(
            f"{company} has no document {', '.join(map(str, unknown))}; nothing changed"
        )
    backup(run.root, path, run)
    source = f"set by {decided_by(actor, is_ai(actor))}"
    with connect(path, write=True) as con, transaction(con):
        con.execute(
            "UPDATE documents SET basis = ?, basis_source = ? WHERE list_contains(?, doc_id)",
            [basis, source, ids],
        )
        unit = con.execute(
            "SELECT DISTINCT doc_id FROM findings WHERE status = 'open' "
            "AND check_name = 'unit_sanity'"
        ).fetchall()
    recheck_held(run, company, [doc_id for (doc_id,) in unit])
    for doc_id in ids:
        run.event("documents", f"{company}: doc_id {doc_id} is {basis} ({source})")
    shown = [d for d in document_list(run.root, company) if d["doc_id"] in ids]
    return [format_document(d) for d in shown]

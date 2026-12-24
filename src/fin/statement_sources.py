"""Which document's statement is used when two loaded ones give the same period and scope:
`fin sources list|use` (docs/product.md, "Which document is current"; owner decision of 2026-12-23).

One document supplies every line of a statement for a period and scope: an audited one before any
other, then the latest filing (view `statement_documents`, place 1). Lines only another document
has are named here, never filled in. The one exception is the user's: a line taken from a document
they name, a row in `source_choices` with their words. Nothing is written to the figure tables."""

from itertools import groupby
from pathlib import Path
from typing import Any

import duckdb

from fin.actor import decided_by, is_ai
from fin.audit.errors import SourceChoiceRefused
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence.engagement import company_database, rupees
from fin.paths import company_db_path

CASE = ("period", "scope", "file_name", "doc_id", "basis", "other_file", "other_doc_id",
        "other_basis")  # fmt: skip
_CASES = """
SELECT * FROM statement_sources WHERE lines_differ > 0 OR len(only_other) > 0
ORDER BY period, scope, doc_id, other_doc_id,
    array_position(['profit_and_loss', 'balance_sheet', 'cash_flow'], statement)
"""
_CHOICES = """
SELECT c.account, c.period, c.scope, c.doc_id, d.file_name, x.value, c.words, c.actor,
    coalesce(f.doc_id = c.doc_id, false) AS in_use
FROM source_choices c
JOIN documents d ON d.doc_id = c.doc_id
LEFT JOIN document_facts x
    ON x.doc_id = c.doc_id AND x.account = c.account AND x.period = c.period AND x.scope = c.scope
LEFT JOIN current_facts f ON f.account = c.account AND f.period = c.period AND f.scope = c.scope
WHERE c.status = 'in_force'
ORDER BY c.period, c.scope, c.account
"""
_GIVEN = """
SELECT x.doc_id, d.file_name, s.audited, s.place FROM document_facts x
JOIN documents d ON d.doc_id = x.doc_id
JOIN statement_documents s
    ON s.doc_id = x.doc_id AND s.statement = x.statement AND s.period = x.period
    AND s.scope = x.scope
WHERE x.account = ? AND x.period = ? AND x.scope = ? ORDER BY s.place
"""


def why(case: dict[str, Any]) -> str:
    """Why the case's document is the one used."""
    if case["basis"] != "audited":
        return "the latest filing"
    if case["other_basis"] == "audited":
        return "the latest audited accounts"
    return "audited before any other"


def cases(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """Per period, scope and pair of documents: the one used, why, the statements, how many lines
    differ, the lines only the other has, and the finding with every line."""
    out = []
    for key, group in groupby(fetch_dicts(con, _CASES), key=lambda r: tuple(r[k] for k in CASE)):
        rows = list(group)
        case: dict[str, Any] = dict(zip(CASE, key, strict=True))
        out.append(
            {
                **case,
                "reason": why(case),
                "statements": [r["statement"] for r in rows],
                "lines_differ": sum(r["lines_differ"] for r in rows),
                "only_other": [account for r in rows for account in r["only_other"]],
                "finding_id": rows[0]["finding_id"],
            }
        )
    return out


def list_sources(root: Path, company: str) -> dict[str, list[dict[str, Any]]]:
    """The `cases`, and the lines the user chose a document for (`choices`)."""
    path = company_db_path(root, company)
    if not path.is_file():
        return {"cases": [], "choices": []}
    ensure_database(path, "company")
    with connect(path) as con:
        return {"cases": cases(con), "choices": fetch_dicts(con, _CHOICES)}


def source_notes(root: Path, company: str, shown: set[tuple[str, str]]) -> list[str]:
    """`format_case` of each case of the periods and scopes shown."""
    listed = list_sources(root, company)["cases"]
    return [format_case(case) for case in listed if (case["period"], case["scope"]) in shown]


def use_document(
    run: Run,
    company: str,
    line: tuple[str, str, str],
    doc_id: int,
    words: str,
    *,
    actor: str,
) -> dict[str, Any]:
    """Take `line` (account, period, scope) from document `doc_id`, kept with the user's words; an
    earlier choice for the line is marked replaced. E878 when no words are given, the document
    does not give the line, no other document does, or an audited document gives it and this one is
    not audited."""
    what = " ".join(line)
    if not words.strip():
        raise SourceChoiceRefused(
            "give the user's words for the choice (--words); nothing changed"
        ).with_context(line=what)
    with company_database(run, company, write=True) as con, transaction(con):
        given = fetch_dicts(con, _GIVEN, list(line))
        chosen = next((d for d in given if d["doc_id"] == doc_id), None)
        problem = None
        if chosen is None or (len(given) < 2 and chosen["place"] == 1):
            has = ", ".join(f"{d['doc_id']} {d['file_name']}" for d in given) or "none"
            problem = f"is not one of several documents that give {what} (loaded with it: {has})"
        elif not chosen["audited"] and given[0]["audited"]:
            problem = f"is not audited, and {given[0]['file_name']}, which is, gives {what}"
        if problem is not None:
            raise SourceChoiceRefused(
                f"document {doc_id} of {company} {problem}; nothing changed"
            ).with_context(line=what, doc_id=doc_id)
        con.execute(
            "UPDATE source_choices SET status = 'replaced' WHERE status = 'in_force' "
            "AND account = ? AND period = ? AND scope = ?",
            list(line),
        )
        con.execute(
            "INSERT INTO source_choices (account, period, scope, doc_id, words, actor, "
            "on_request, status, run_id, chosen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'in_force', ?, ?)",
            [*line, doc_id, words, actor, is_ai(actor), run.run_id, utcnow()],
        )
    choices = list_sources(run.root, company)["choices"]
    return next(c for c in choices if (c["account"], c["period"], c["scope"]) == line)


def format_case(case: dict[str, Any]) -> str:
    statements = ", ".join(s.replace("_", " ") for s in case["statements"])
    text = (
        f"{case['period']} {case['scope']}: {statements} from {case['file_name']} (document "
        f"{case['doc_id']}, {case['basis']}): {case['reason']}"
    )
    other = f"{case['other_file']} (document {case['other_doc_id']}, {case['other_basis']})"
    if case["lines_differ"]:
        finding = f", finding {case['finding_id']}" if case["finding_id"] else ""
        text += f"; {case['lines_differ']} lines differ in {other}{finding}"
    if case["only_other"]:
        text += f"; only {other} has {', '.join(case['only_other'])}: not in the figures"
    return text


def format_choice(choice: dict[str, Any]) -> str:
    unused = "" if choice["in_use"] else "; not in use: an audited document gives the line"
    return (
        f"{choice['account']} {choice['period']} {choice['scope']}: "
        f"{rupees(choice['value']) if choice['value'] is not None else 'no figure'} from "
        f"{choice['file_name']} (document {choice['doc_id']}), the choice of "
        f'{decided_by(choice["actor"], choice["on_request"])}: "{choice["words"]}"{unused}'
    )

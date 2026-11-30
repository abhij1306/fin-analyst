"""Two loaded documents of the same standing that disagree on a figure (rule `source_conflict`,
owner decision 11, SPEC-22): `fin sources list|use`. The view `current_facts` uses the user's
choice for the case when there is one, else the more conservative figure (`account_sides`: lower
for revenue, profit, cash and assets, higher for costs, debt and liabilities), after the
audited-over-provisional rule. Nothing is written to the figure tables: a choice is a row in
`source_choices`, kept with the user's words, and both figures and the cross-document finding stay
listed (view `source_conflicts`). Under `source_conflict = ask` every case not chosen is listed as
held for the user; the views use the conservative figure meanwhile, and the outputs say so."""

from itertools import groupby
from pathlib import Path
from typing import Any

from fin.actor import is_ai, label
from fin.audit.errors import SourceChoiceRefused
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, rupees
from fin.metrics.export import refresh_analytics
from fin.paths import company_db_path
from fin.playbook import Resolved, rule

KEY = ("account", "period", "scope")
NUMBER = {2: "two", 3: "three", 4: "four"}


def reason(docs: list[dict[str, Any]], conflict: Resolved) -> str:
    """Why the case's figure is the one used."""
    chosen = next((d for d in docs if d["chosen_by"] == "user"), None)
    if chosen is not None:
        return f'the user\'s choice ({label(chosen["actor"])}): "{chosen["words"]}"'
    count = NUMBER.get(len(docs), str(len(docs)))
    side = f"{docs[0]['conservative']} of {count} {docs[0]['basis']} documents"
    if conflict.value == "ask":
        rule_text = f"source_conflict = ask, {conflict.source}"
        return f"held for the user; the {side} is used meanwhile ({rule_text})"
    return f"{side}: {conflict.source}"


def list_conflicts(root: Path, company: str) -> dict[str, Any]:
    """Every case: its documents and figures, the one used, why, and the finding to name in
    `fin sources use`; with rule `source_conflict` as read."""
    conflict = rule(root, company, "source_conflict")
    with connect(company_db_path(root, company)) as con:
        rows = fetch_dicts(
            con, "SELECT * FROM source_conflicts ORDER BY account, period, scope, doc_id"
        )
    cases = []
    for key, group in groupby(rows, key=lambda r: tuple(r[k] for k in KEY)):
        docs = list(group)
        cases.append(
            {
                **dict(zip(KEY, key, strict=True)),
                "finding_id": docs[0]["finding_id"],
                "documents": docs,
                "held": conflict.value == "ask" and docs[0]["chosen_by"] != "user",
                "reason": reason(docs, conflict),
            }
        )
    return {"rule": conflict, "cases": cases}


def use_document(
    run: Run, company: str, finding_id: int, doc_id: int, words: str, *, actor: str
) -> dict[str, Any]:
    """Use document `doc_id`'s figure for the case of cross-document finding `finding_id`, kept
    with the user's words; an earlier choice for the case is marked replaced. E878 when the finding
    is not such a case, the document is not one of it, or no words are given."""
    if not words.strip():
        raise SourceChoiceRefused(
            "give the user's words for the choice (--words); nothing changed"
        ).with_context(finding_id=finding_id)
    with company_database(run, company, write=True) as con, transaction(con):
        found = con.execute(
            "SELECT label, period, scope FROM findings WHERE finding_id = ? "
            "AND check_name = 'cross_document' AND status IN ('open', 'accepted')",
            [finding_id],
        ).fetchone()
        docs = (
            fetch_dicts(
                con,
                "SELECT * FROM source_conflicts WHERE account = ? AND period = ? AND scope = ? "
                "ORDER BY doc_id",
                list(found),
            )
            if found
            else []
        )
        if found is None or not docs:
            raise SourceChoiceRefused(
                f"finding {finding_id} of {company} is not two documents of the same standing that "
                f"disagree (fin sources list {company}); nothing changed"
            ).with_context(finding_id=finding_id)
        if doc_id not in {d["doc_id"] for d in docs}:
            raise SourceChoiceRefused(
                f"document {doc_id} is not one of finding {finding_id}'s "
                f"({', '.join(str(d['doc_id']) for d in docs)}); nothing changed"
            ).with_context(finding_id=finding_id, doc_id=doc_id)
        con.execute(
            "UPDATE source_choices SET status = 'replaced' WHERE status = 'in_force' "
            "AND account = ? AND period = ? AND scope = ?",
            list(found),
        )
        con.execute(
            "INSERT INTO source_choices (finding_id, account, period, scope, doc_id, words, "
            "actor, on_request, status, run_id, chosen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_force', ?, ?)",
            [finding_id, *found, doc_id, words, actor, is_ai(actor), run.run_id, utcnow()],
        )
    refresh_analytics(run, [company])
    case = next(
        c
        for c in list_conflicts(run.root, company)["cases"]
        if c["account"] == found[0] and c["period"] == found[1] and c["scope"] == found[2]
    )
    return case


def format_case(case: dict[str, Any]) -> list[str]:
    """The case, each document's figure (* the one used), and why."""
    head = f"{case['account']} {case['period']} {case['scope']} (finding {case['finding_id']})"
    lines = [f"{head}: {case['reason']}"]
    for d in case["documents"]:
        mark = "*" if d["used"] else " "
        lines.append(
            f"  {mark} document {d['doc_id']} {d['file_name']} ({d['basis']}): {rupees(d['value'])}"
        )
    return lines

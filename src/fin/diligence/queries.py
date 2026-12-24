"""Accountant queries (`fin query ...`): questions for the company's accountant.

A difference in diligence data is the company's: it is queried, never fixed. Claude drafts a query
(raised from a finding, or by hand with its amount, period and sources); the user approves it; the
user sends it and says so (`fin query sent`: fin never sends anything); the answer is recorded and
the query closed. Status flow (table `accountant_queries`, db/schema/diligence.sql):

    draft -> approved -> sent -> answered -> closed, and withdrawn from any status before closed.

An approved query the user can explain is answered with that explanation without being sent.

Raising a query from a finding copies its period, scope, difference and sources; the finding itself
is not changed. A query's amount is the amount at issue without its sign, whatever raised it: one
figure's difference without its sign, or for several lines (`fin query raise --items`, forensic
flags) their differences added up without their signs (`amount_at_issue`); the question and the
lines keep the signs. Every query raised, edited or changed is appended to the audit table
`diligence_events`.
"""

import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import DiligenceChangeRefused, QueryPeriodInvalid, UnknownToken
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, record_event, require_open, rupees
from fin.diligence.mask import PREFIX
from fin.output.listed import cut
from fin.wording import listed

TOKEN = re.compile(r"(?<![\w-])(?:" + "|".join(PREFIX.values()) + r")-\d{4,}(?![\w-])")

MAX_WORDING = 2000
WORDS = 90

SELECT = "SELECT q.*, i.topic FROM accountant_queries q LEFT JOIN inquiries i USING (query_id)"

TRANSITIONS = {
    "approved": ("draft",),
    "sent": ("approved",),
    "answered": ("approved", "sent"),
    "closed": ("answered",),
    "withdrawn": ("draft", "approved", "sent", "answered"),
}


def amount_at_issue(amount: Decimal | None) -> Decimal | None:
    """The amount a query stores: without its sign (None stays None: no rupee value)."""
    return None if amount is None else abs(Decimal(amount))


def allowed(current: str, target: str) -> bool:
    """Whether a query in status `current` may become `target`."""
    return current in TRANSITIONS.get(target, ())


def finding_sources(finding: dict[str, Any]) -> str:
    """Where a finding's two figures are: '<file> <sheet!cell or page>; <other file> <ref>'; the
    two files alone for a difference in many lines."""
    parts = []
    if finding["fin_source"]:
        parts.append(f"{finding['file_name']} {finding['fin_source']}")
    if finding["other_source"]:
        other_file = finding["other_file"] or finding["file_name"]
        parts.append(f"{other_file} {finding['other_source']}")
    if not parts and finding["other_file"]:
        parts = [finding["file_name"], finding["other_file"]]
    return "; ".join(parts) or (finding["file_name"] or f"finding {finding['finding_id']}")


def _get(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], company: str, query_id: int
) -> dict[str, Any]:
    rows = fetch_dicts(
        con,
        f"{SELECT} WHERE q.query_id = ? AND q.engagement_id = ?",
        [query_id, engagement["engagement_id"]],
    )
    if not rows:
        raise DiligenceChangeRefused(
            listed(
                f"query {query_id} is not a query of {company}'s open engagement "
                f"#{engagement['engagement_id']}; nothing changed",
                company,
                "queries",
            )
        )
    return rows[0]


def check_tokens(con: duckdb.DuckDBPyConnection, text: str) -> None:
    """E861 when the wording names a token (CUST-0001, ...) the company's masked names do not have:
    the export could not write it as a name, so it is refused while the query is a draft."""
    known = {t for (t,) in con.execute("SELECT token FROM mask_values").fetchall()}
    unknown = sorted({t for t in TOKEN.findall(text) if t not in known})
    if unknown:
        raise UnknownToken(
            f"{', '.join(unknown)} is not a token of this company's masked names; nothing raised "
            "or changed. Use the tokens fin prints (`fin sql` on register_lines, ledger_entries "
            "or bank_lines)"
        )


def periods_of(engagement: dict[str, Any]) -> list[str]:
    """The engagement's annual periods and its stub."""
    return [
        *engagement["periods"].split(","),
        *([engagement["stub"]] if engagement["stub"] else []),
    ]


def _insert(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    values: dict[str, Any],
) -> dict[str, Any]:
    check_wording(values["question"])
    check_tokens(con, f"{values['question']} {values['sources'] or ''}")
    now = utcnow()
    row = {
        "engagement_id": engagement["engagement_id"],
        **values,
        "amount": amount_at_issue(values["amount"]),
        "status": "draft",
        "created_run_id": run.run_id,
        "created_at": now,
        "status_run_id": run.run_id,
        "status_at": now,
    }
    new = con.execute(
        f"INSERT INTO accountant_queries ({', '.join(row)}) "
        f"VALUES ({', '.join('?' for _ in row)}) RETURNING query_id",
        list(row.values()),
    ).fetchone()
    assert new is not None
    record_event(run, company, con, "query", new[0])
    return _get(con, engagement, company, new[0])


def draft_in(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    values: dict[str, Any],
) -> dict[str, Any]:
    """Add a draft query in the caller's transaction (a reconciliation's line): `values` are
    origin, finding_id, period, scope, question, amount and sources."""
    return _insert(run, company, con, engagement, values)


def raise_from_finding(run: Run, company: str, finding_id: int, question: str) -> dict[str, Any]:
    """A draft query on an open or accepted finding: its period, scope, difference (as the amount)
    and sources. E805 for an unknown finding or one no longer open or accepted; E881 when its
    period is not a year of the engagement nor its stub."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        rows = fetch_dicts(con, "SELECT * FROM findings WHERE finding_id = ?", [finding_id])
        if not rows or rows[0]["status"] not in ("open", "accepted"):
            state = "does not exist" if not rows else f"is {rows[0]['status']}"
            raise DiligenceChangeRefused(
                listed(
                    f"finding {finding_id} of {company} {state}; nothing raised. Raise queries "
                    "from open or accepted findings",
                    company,
                    "findings",
                )
            )
        finding = rows[0]
        period = finding["period"]
        if period not in periods_of(engagement) and finding["file_id"] is not None:
            row = con.execute(
                "SELECT period FROM source_files WHERE file_id = ?", [finding["file_id"]]
            ).fetchone()
            period = row[0] if row else period
        if period not in periods_of(engagement):
            raise QueryPeriodInvalid(
                f"finding {finding_id} of {company} is on {period}, not a period of the open "
                f"engagement ({', '.join(periods_of(engagement))}); nothing raised"
            ).with_context(finding_id=finding_id, period=period)
        values = {
            "origin": "finding",
            "finding_id": finding_id,
            "period": period,
            "scope": finding["scope"],
            "question": question,
            "amount": finding["difference"],
            "sources": finding_sources(finding),
        }
        return _insert(run, company, con, engagement, values)


def raise_manual(
    run: Run,
    company: str,
    *,
    amount: Decimal,
    period: str,
    scope: str | None,
    sources: str,
    question: str,
) -> dict[str, Any]:
    """A draft query with the amount, period, scope and sources given. E881 for a period that is
    not a year of the engagement nor its stub."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        values = {"amount": amount, "period": period, "scope": scope, "sources": sources}
        _refuse_same_draft(con, engagement, question=question, **values)
        return manual_in(run, company, con, engagement, question=question, **values)


def check_wording(question: str) -> None:
    """E805 for a wording over MAX_WORDING characters."""
    if len(question) > MAX_WORDING:
        raise DiligenceChangeRefused(
            f"the wording is {len(question):,} characters; a query's wording is at most "
            f"{MAX_WORDING:,}. Nothing raised or changed"
        )


def _refuse_same_draft(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], **values: Any
) -> None:
    """E805 when a draft of the engagement has this wording, amount, period, scope and sources: a
    form sent twice records one draft."""
    same = con.execute(
        "SELECT min(query_id) FROM accountant_queries WHERE engagement_id = ? AND status = 'draft' "
        "AND question = ? AND amount IS NOT DISTINCT FROM ? AND period IS NOT DISTINCT FROM ? "
        "AND scope IS NOT DISTINCT FROM ? "
        "AND sources = ?",
        [
            engagement["engagement_id"],
            values["question"],
            amount_at_issue(values["amount"]),
            values["period"],
            values["scope"],
            values["sources"],
        ],
    ).fetchone()
    if same is not None and same[0] is not None:
        raise DiligenceChangeRefused(
            f"query #{same[0]} is already a draft with this wording, amount, period and sources; "
            "nothing raised"
        )


def manual_in(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    *,
    amount: Decimal,
    period: str,
    scope: str | None,
    sources: str,
    question: str,
) -> dict[str, Any]:
    """`raise_manual` in the caller's transaction (a reference figure's query, which links it)."""
    if period not in periods_of(engagement):
        raise QueryPeriodInvalid(
            f"{period} is not a period of {company}'s open engagement "
            f"({', '.join(periods_of(engagement))}); nothing raised"
        )
    values = {
        "origin": "manual",
        "finding_id": None,
        "period": period,
        "scope": scope,
        "question": question,
        "amount": amount,
        "sources": sources,
    }
    return _insert(run, company, con, engagement, values)


def edit(run: Run, company: str, query_id: int, question: str) -> dict[str, Any]:
    """Change a draft's wording. E805 unless the query is a draft."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        row = _get(con, engagement, company, query_id)
        if row["status"] != "draft":
            raise DiligenceChangeRefused(
                f"query {query_id} of {company} is {row['status']}; only a draft can be edited. "
                "Nothing changed"
            )
        check_wording(question)
        check_tokens(con, question)
        con.execute(
            "UPDATE accountant_queries SET question = ? WHERE query_id = ?", [question, query_id]
        )
        record_event(run, company, con, "query", query_id)
        return _get(con, engagement, company, query_id)


def set_status(
    run: Run,
    company: str,
    ids: list[int],
    target: str,
    *,
    answer: str | None = None,
    answer_source: str | None = None,
    note: str | None = None,
    on_change: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """Move every query in `ids` to `target` (with the answer, or the reason for a withdrawal), all
    or none. E805 for an unknown id or a change TRANSITIONS does not allow. `on_change` runs after
    the change, inside its transaction (a reply's archive copy): when it raises, nothing changes."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        for row in [_get(con, engagement, company, query_id) for query_id in ids]:
            if not allowed(row["status"], target):
                before = " or ".join(TRANSITIONS[target])
                raise DiligenceChangeRefused(
                    f"query {row['query_id']} of {company} is {row['status']}; only a query that "
                    f"is {before} can become {target}. Nothing changed"
                )
        for query_id in ids:
            con.execute(
                "UPDATE accountant_queries SET status = ?, status_run_id = ?, status_at = ?, "
                "answer = coalesce(?, answer), answer_source = coalesce(?, answer_source), "
                "note = coalesce(?, note) WHERE query_id = ?",
                [target, run.run_id, utcnow(), answer, answer_source, note, query_id],
            )
            record_event(run, company, con, "query", query_id)
        if on_change is not None:
            on_change()
        return [_get(con, engagement, company, query_id) for query_id in ids]


def movable(run: Run, company: str, target: str) -> list[int]:
    """The ids of the open engagement's queries that may become `target`."""
    rows = list_queries(run, company)
    return [row["query_id"] for row in rows if allowed(row["status"], target)]


def list_queries(run: Run, company: str, status: str | None = None) -> list[dict[str, Any]]:
    """The open engagement's queries (only those in `status` when given), by id."""
    with company_database(run, company) as con:
        engagement = require_open(con, company)
        only = "" if status is None else " AND q.status = ?"
        return fetch_dicts(
            con,
            f"{SELECT} WHERE q.engagement_id = ?{only} ORDER BY q.query_id",
            [engagement["engagement_id"], *([] if status is None else [status])],
        )


def said(row: dict[str, Any]) -> str:
    """'#7 draft FY25 standalone ₹1,200.00 (manual)': a query without its wording, which whoever
    raised or decided it has just read."""
    origin = f"finding {row['finding_id']}" if row["origin"] == "finding" else row["origin"]
    if row.get("topic"):
        origin = f"inquiry: {row['topic']}"
    where = " ".join(x for x in (row["period"], row["scope"]) if x) or "-"
    return f"#{row['query_id']} {row['status']} {where} {rupees(row['amount'])} ({origin})"


def query_line(row: dict[str, Any]) -> str:
    """A query in a list: a draft with its wording, one already decided with the start of it and
    of its answer."""
    if row["status"] == "draft":
        return f"{said(row)}: {row['question']}"
    answer = f"; answer: {cut(row['answer'], WORDS)}" if row["answer"] is not None else ""
    return f"{said(row)}: {cut(row['question'], WORDS)}{answer}"


def format_query(row: dict[str, Any]) -> str:
    lines = [f"{said(row)}: {row['question']}", f"    sources: {row['sources']}"]
    if row["answer"] is not None:
        source = f" [{row['answer_source']}]" if row["answer_source"] else ""
        lines.append(f"    answer: {row['answer']}{source}")
    if row["note"] is not None:
        lines.append(f"    withdrawn: {row['note']}")
    return "\n".join(lines)

"""Management figures (`fin claims add|list|drop|query`, SPEC-22 item 2): stored in
`management_claims` (db/schema/claims.sql), never as figures, and compared with the books by the
table macro `claims_vs_books`. Claude adds a figure from a document it read, naming the file and
page; a figure of the user's own is stored only in the user's words. Where a figure and the books
disagree, rule `source_conflict` picks the figure used and says why; both stay shown. A query on a
figure is a draft on inquiry topic `mis_kpi` with both figures, for the user to approve."""

import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import duckdb

from fin.actor import is_ai
from fin.audit.errors import ClaimRefused, ClaimUnknown
from fin.audit.logger import Run
from fin.claims import MEASURES
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts, fetch_one, remembered_dicts
from fin.diligence import queries
from fin.diligence.engagement import (
    company_database,
    open_engagement_row,
    record_event,
    require_open,
    rupees,
)
from fin.diligence.inquiries import check_topic, inquiry_topics
from fin.paths import company_db_path
from fin.playbook import Resolved, rule, values

TOPIC = "mis_kpi"
STANDALONE = "standalone"
SCOPES = (STANDALONE, "consolidated")
GROUP = re.compile(r"(?<![a-z])(?:groups?|consolidated)(?![a-z])", re.IGNORECASE)
SEEN = """
SELECT 1 FROM (
    SELECT file_name FROM documents UNION ALL SELECT file_name FROM source_files
    UNION ALL SELECT file_name FROM table_files UNION ALL SELECT file_name FROM reference_files
    UNION ALL SELECT file_name FROM operating_files UNION ALL SELECT file_name FROM disclosure_files
) WHERE file_name = ?
"""
COMPARE = "SELECT * FROM claims_vs_books() WHERE engagement_id = ?"
_STATED = "SELECT count(*) FROM management_claims WHERE engagement_id = ? AND status = 'stated'"


def parse_value(text: str, unit: str, measure: str = "") -> Decimal:
    """The figure as stated: a number; a share is a fraction from 0 to 1 (net retention may be above
    1, up to 10), a count a whole number, an amount in rupees never a fraction of one (a share given
    for it). E875 otherwise."""
    try:
        value = Decimal(text.replace(",", "").strip())
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite():
        raise ClaimRefused(f"{text!r} is not a number; nothing stored").with_context(value=text)
    most = 10 if measure == "net_retention" else 1
    if unit == "share" and not 0 <= value <= most:
        raise ClaimRefused(
            f"{text} is not a share: give a fraction from 0 to {most} (0.42 for 42%); "
            "nothing stored"
        ).with_context(value=text)
    if unit == "rupees" and 0 < abs(value) < 1:
        raise ClaimRefused(
            f"{text} is less than one rupee and {measure} is an amount in rupees: give the amount; "
            "a share is compared only by a share measure (top10_share); nothing stored"
        ).with_context(value=text)
    if unit == "count" and (value < 0 or value != value.to_integral_value()):
        raise ClaimRefused(f"{text} is not a count; nothing stored").with_context(value=text)
    return value


def _check(measure: str, part: str | None, scope: str, source: tuple[Any, ...]) -> None:
    if measure not in MEASURES:
        raise ClaimRefused(
            f"{measure!r} is not a measure fin compares; use one of: {', '.join(MEASURES)}. "
            "Nothing stored"
        ).with_context(measure=measure)
    if MEASURES[measure].per_product_line != (part is not None):
        need = "needs a part (--part)" if part is None else "has no part"
        raise ClaimRefused(f"{measure} {need}; nothing stored").with_context(measure=measure)
    if scope not in SCOPES:
        raise ClaimRefused(f"scope is one of {', '.join(SCOPES)}; nothing stored")
    source_file, source_ref, words = source
    if bool(source_file and source_ref) == bool(words) or bool(source_file) != bool(source_ref):
        raise ClaimRefused(
            "give the figure's source: the document and its page or sheet!cell (--file and "
            "--ref), or the user's own words (--words), one of the two; nothing stored"
        ).with_context(measure=measure)


def _check_file(con: duckdb.DuckDBPyConnection, file: str) -> None:
    """E875 when the document is neither a file fin has seen for the company nor one on disk."""
    path = Path(file).expanduser()
    if path.is_file() or con.execute(SEEN, [path.name]).fetchone():
        return
    raise ClaimRefused(
        f"--file {file!r} is neither a file loaded for the company nor one that exists; give its "
        "name as loaded or its path. Nothing stored"
    ).with_context(file=file)


def _scope(scope: str | None, texts: tuple[str | None, ...]) -> str:
    """The scope given, else standalone; E875 when the claim's own text says it is the group's."""
    if scope is None and any(GROUP.search(text) for text in texts if text):
        raise ClaimRefused(
            "the figure's text says group or consolidated: give --scope consolidated, or --scope "
            "standalone if it is the company's own. Nothing stored"
        )
    return scope or STANDALONE


def add(
    run: Run,
    company: str,
    *,
    measure: str,
    period: str,
    value: str,
    source: tuple[str | None, str | None, str | None],
    part: str | None = None,
    scope: str | None = None,
    actor: str,
) -> dict[str, Any]:
    """Store one management figure; `source` is (file, page or cell, the user's words). E875 for an
    unknown measure, a product line where none belongs (or none where one is needed), no source, a
    period not in the open engagement or a value that is not a number; E803 with no engagement."""
    scope = _scope(scope, (measure, part, *source))
    _check(measure, part, scope, source)
    unit = MEASURES[measure].unit
    amount = parse_value(value, unit, measure)
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        if period not in queries.periods_of(engagement):
            raise ClaimRefused(
                f"{period} is not a period of {company}'s open engagement "
                f"({', '.join(queries.periods_of(engagement))}); nothing stored"
            ).with_context(period=period)
        if source[0]:
            _check_file(con, source[0])
        now = utcnow()
        [[claim_id]] = con.execute(
            "INSERT INTO management_claims (engagement_id, measure, period, scope, part, value, "
            "unit, source_file, source_ref, words, actor, on_request, status, run_id, added_at, "
            "status_run_id, status_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'stated', ?, ?, "
            "?, ?) RETURNING claim_id",
            [
                engagement["engagement_id"],
                measure,
                period,
                scope,
                part,
                amount,
                unit,
                *source,
                actor,
                is_ai(actor),
                run.run_id,
                now,
                run.run_id,
                now,
            ],
        ).fetchall()
        record_event(run, company, con, "claim", claim_id)
    return compare(run.root, company, claim_id=claim_id)["claims"][0]


def drop(run: Run, company: str, claim_id: int) -> dict[str, Any]:
    """Set a management figure aside (status dropped; kept for the audit). E876 unless it is a
    stated figure of the open engagement."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        _stated(con, company, engagement, claim_id)
        con.execute(
            "UPDATE management_claims SET status = 'dropped', status_run_id = ?, status_at = ? "
            "WHERE claim_id = ?",
            [run.run_id, utcnow(), claim_id],
        )
        record_event(run, company, con, "claim", claim_id)
        [row] = fetch_dicts(con, "SELECT * FROM management_claims WHERE claim_id = ?", [claim_id])
        return row


def _stated(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], claim_id: int
) -> dict[str, Any]:
    rows = fetch_dicts(
        con,
        "SELECT * FROM management_claims WHERE claim_id = ? AND engagement_id = ? "
        "AND status = 'stated'",
        [claim_id, engagement["engagement_id"]],
    )
    if not rows:
        raise ClaimUnknown(
            f"no stated management figure #{claim_id} in {company}'s open engagement "
            f"(fin claims list {company}); nothing changed"
        ).with_context(claim_id=claim_id)
    return rows[0]


def used(row: dict[str, Any], conflict: Resolved) -> tuple[Any, str]:
    """(the figure used, why) for one comparison row under rule `source_conflict`."""
    if row["verdict"] == "no_books_figure":
        return None, "no books figure: the management figure is shown, not used"
    if row["verdict"] == "ties":
        return row["books_value"], "the books figure: the two tie"
    if conflict.value == "ask":
        return None, f"held for the user (source_conflict = ask, {conflict.source})"
    side = MEASURES[row["measure"]].conservative
    return (
        row["conservative_value"],
        f"the {row['conservative_from']}, the {side} of the two "
        f"(source_conflict = conservative, {conflict.source})",
    )


def compare(root: Path, company: str, *, claim_id: int | None = None) -> dict[str, Any]:
    """The open engagement's stated management figures against the books (`claims_vs_books`),
    each with the figure used and why, and the two rules read with their sources; `open` is
    False (and no figures) when the company has no open engagement. With no figure stated the
    comparison is not planned (binding `books_measures` takes most of a second)."""
    conflict = rule(root, company, "source_conflict")
    with connect(company_db_path(root, company)) as con:
        close = values.read(con, "claim_close_pct")
        engagement = open_engagement_row(con)
        if engagement is None:
            return {"claims": [], "rules": [close, conflict], "open": False}
        sql = COMPARE + (" AND claim_id = ?" if claim_id is not None else "") + " ORDER BY claim_id"
        args = [engagement["engagement_id"]]
        stated = fetch_one(con, _STATED, args)[0]
        params = args + ([claim_id] if claim_id is not None else [])
        rows = remembered_dicts(con, sql, params) if stated else []
    for row in rows:
        row["used_value"], row["used_reason"] = used(row, conflict)
    return {"claims": rows, "rules": [close, conflict], "open": True}


def query(run: Run, company: str, claim_id: int, question: str) -> dict[str, Any]:
    """A draft query on inquiry topic `mis_kpi` with both figures in its sources, the difference
    without its sign as its amount for a figure in rupees; the figure keeps the link. E876 for an
    unknown or dropped figure or one already in a query that is not withdrawn; E910 when `mis_kpi`
    is not an inquiry topic (`inquiry_topics`); the query's own refusals (E861)."""
    check_topic(TOPIC, inquiry_topics(run.root, company))
    row = compare(run.root, company, claim_id=claim_id)["claims"]
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        claim = _stated(con, company, engagement, claim_id)
        linked = con.execute(
            "SELECT query_id, status FROM accountant_queries WHERE query_id = ? "
            "AND status <> 'withdrawn'",
            [claim["query_id"]],
        ).fetchone()
        if linked is not None:
            raise ClaimUnknown(
                f"management figure #{claim_id} of {company} is already in query #{linked[0]} "
                f"({linked[1]}); nothing raised. Withdraw it first to raise a new one"
            ).with_context(claim_id=claim_id, query_id=linked[0])
        [cmp] = row
        money = cmp["unit"] == "rupees" and cmp["difference"] is not None
        draft = queries.draft_in(
            run,
            company,
            con,
            engagement,
            {
                "origin": "manual",
                "finding_id": None,
                "period": cmp["period"],
                "scope": cmp["scope"],
                "question": question,
                "amount": abs(cmp["difference"]) if money else None,
                "sources": sources(cmp),
            },
        )
        con.execute("INSERT INTO inquiries VALUES (?, ?)", [draft["query_id"], TOPIC])
        con.execute(
            "UPDATE management_claims SET query_id = ? WHERE claim_id = ?",
            [draft["query_id"], claim_id],
        )
        record_event(run, company, con, "claim", claim_id)
        return {**draft, "topic": TOPIC}


def sources(row: dict[str, Any]) -> str:
    """'management figure <value>: <source>; books <value>: <source>' (or 'no books figure')."""
    books = (
        f"books {figure(row['books_value'], row['unit'])}: {row['books_source']}"
        if row["books_value"] is not None
        else "no books figure"
    )
    claim = figure(row["claim_value"], row["unit"])
    return f"management figure {claim}: {row['claim_source']}; {books}"


def figure(value: Any, unit: str, money: Callable[[Any], str] = rupees) -> str:
    """A value in its unit: `money` for rupees, 1,250 for a count, 42.50% for a share."""
    if value is None:
        return "-"
    amount = Decimal(str(value))
    if unit == "share":
        return f"{amount * 100:.2f}%"
    if unit == "count":
        return f"{amount:,.0f}"
    return money(amount.quantize(Decimal("0.01")))


def format_claim(row: dict[str, Any], money: Callable[[Any], str] = rupees) -> str:
    """One comparison row: the figure, the books, the difference, the verdict, the figure used."""
    unit = row["unit"]
    what = " ".join(x for x in (row["period"], row["scope"], row["measure"], row["part"]) if x)
    share = row["difference_share"]
    pct = "" if share is None else f" ({Decimal(str(share)) * 100:.2f}%)"
    linked = f" | query #{row['query_id']}" if row["query_id"] is not None else ""
    return (
        f"#{row['claim_id']} {what}: management {figure(row['claim_value'], unit, money)} "
        f"[{row['claim_source']}] | books {figure(row['books_value'], unit, money)}"
        f"{' [' + row['books_source'] + ']' if row['books_source'] else ''} | difference "
        f"{figure(row['difference'], unit, money)}{pct} | {row['verdict']} | used "
        f"{figure(row['used_value'], unit, money)}: {row['used_reason']}{linked}"
    )


def format_rules(rules: list[Resolved]) -> list[str]:
    return [f"rule {r.rule} = {r.shown} ({r.source})" for r in rules]

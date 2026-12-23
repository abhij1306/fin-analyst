"""What a query export holds: the approved queries (issues), their lines, and the real names.

An issue is an approved `accountant_queries` row. A query raised from reconciliation lines has its
lines in `query_items`: the count and value of each kind of difference come from them. Claude drafts
with tokens (`CUST-0001`); the export is the one place that reads `mask_values` and writes the real
value in their place (`Unmasker`), except a bank account number in a source file name, which stays
its token. A token with no real value is E861: it is never written as is.
"""

import re
from dataclasses import dataclass, field
from typing import Any

import duckdb

from fin import wording
from fin.audit.errors import NothingToExport, QueryLinesSuperseded, UnknownToken
from fin.db.rows import fetch_dicts
from fin.diligence.bank_mask import account_masker
from fin.diligence.engagement import rupees
from fin.diligence.mask import PREFIX
from fin.reconcile.format import LEFT
from fin.reconcile.items import kind_text, kind_totals, line_rupees
from fin.reconcile.store import TOTAL, small_lines, superseded

TOKEN = re.compile(r"(?<![\w-])(?:" + "|".join(PREFIX.values()) + r")-\d{4,}(?![\w-])")


SIDES = ("first source", "second source")


class Unmasker:
    """Real values for tokens, read from `mask_values` once. Unknown tokens are collected."""

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.names = dict(con.execute("SELECT token, real_value FROM mask_values").fetchall())
        self.unknown: set[str] = set()
        self.accounts = account_masker(con)

    def source(self, text: Any) -> Any:
        """A source text (file name and sheet!row) with its tokens real, except a bank account
        number in a file name, which stays its token (owner, 2026-11-30, decision 5)."""
        return self.accounts(self(text))

    def __call__(self, text: Any) -> Any:
        if not isinstance(text, str):
            return text

        def real(match: re.Match[str]) -> str:
            token = match.group(0)
            if token not in self.names:
                self.unknown.add(token)
            return self.names.get(token, token)

        return TOKEN.sub(real, text)

    def check(self) -> None:
        if self.unknown:
            raise UnknownToken(
                f"{', '.join(sorted(self.unknown))} has no real value in the masked names of "
                "this company; nothing written. Correct the token in the query (fin query edit "
                "while it is a draft) or the line's source"
            )


@dataclass
class Issue:
    query: dict[str, Any]
    lines: list[dict[str, Any]] = field(default_factory=list)
    kinds: list[dict[str, Any]] = field(default_factory=list)
    small: list[dict[str, Any]] = field(default_factory=list)
    """The lines a total of small differences among `lines` adds up: listed after them with their
    sources, never counted again in `kinds` or the amount."""

    @property
    def query_id(self) -> int:
        return int(self.query["query_id"])

    @property
    def title(self) -> str:
        parts = (self.query["period"], self.query["scope"], self.query.get("topic"))
        return " ".join(x for x in parts if x) or "-"

    @property
    def amount(self) -> Any:
        """The query's amount, None when its lines differ in several ways: a receipt with no invoice
        and an invoice with no receipt are not one amount (`difference_text` gives each)."""
        return None if len(self.kinds) > 1 else self.query["amount"]

    def difference_text(self) -> str:
        """'3 only in register ₹4,00,000.00; 1 different amounts ₹50,000.00'."""
        return "; ".join(kind_text(k["count"], k["label"], k["value"]) for k in self.kinds)


def line_difference(line: dict[str, Any]) -> str:
    """The line's difference in rupees; in its own currency when it has no rupee value."""
    value = line_rupees(line)
    return rupees(value) if value is not None else f"{line['currency']} {line['difference']:,}"


def label(name: str, kind: str) -> str:
    """What a kind of difference means in a reconciliation: 'only in the register', 'only in the
    books', 'amounts differ'."""
    first, second = LEFT.get(name, SIDES)
    return {
        "left_only": f"only in the {first}",
        "right_only": f"only in the {second}",
        "difference": "amounts differ",
        "gst": "differs by GST",
        "tds": "differs by TDS",
        "fx": "in foreign currency",
        "undated": "no service dates",
    }.get(kind, kind.replace("_", " "))


_COLUMNS = (
    "SELECT i.item_id, r.name, i.kind, i.level, i.key, i.left_amount, i.right_amount, "
    "i.difference, i.currency, i.amount_inr, i.left_source, i.right_source, i.note, i.party, "
    "i.line_date AS day, i.recon_id, i.needs_query, r.threshold "
    "FROM recon_items i JOIN recon_runs r USING (recon_id) "
)
_LINES = _COLUMNS + ("JOIN query_items q USING (item_id) WHERE q.query_id = ? ORDER BY i.item_id")
_RUN = _COLUMNS + "WHERE i.recon_id = ? ORDER BY i.item_id"


def _small(con: duckdb.DuckDBPyConnection, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The lines added up in each `store.TOTAL` among the lines, read from its run."""
    return [
        small
        for total in lines
        if total["level"] == "total" and total["key"] == TOTAL
        for small in small_lines(fetch_dicts(con, _RUN, [total["recon_id"]]), total["threshold"])
    ]


def _refuse_superseded(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], ids: list[int]
) -> None:
    """E862 when an approved query holds a line a later run of its reconciliation did not carry:
    the accountant would be sent a figure the current data no longer shows."""
    old = superseded(con, engagement["engagement_id"], query_ids=ids)
    if old:
        held = "; ".join(
            f"query #{x['query_id']}: {x['name']} {x['period']} {x['level']} {x['key']} "
            f"[item #{x['item_id']}]"
            for x in old
        )
        queries = " ".join(sorted({str(x["query_id"]) for x in old}, key=int))
        raise QueryLinesSuperseded(
            f"{company}: approved queries hold reconciliation lines that a later run changed or "
            f"no longer has ({held}); nothing written. Withdraw them when the user says so "
            f"(`fin query withdraw {company} {queries} --reason ...`), raise the current lines "
            "again from the latest `fin reconcile`, and export"
        ).with_context(queries=sorted({x["query_id"] for x in old}))


def approved_issues(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any]
) -> list[Issue]:
    """The open engagement's approved queries, with their lines and the count and value (the
    lines' differences without their signs) of each kind. E858 when there are none; E862 when one
    holds a line a later run of its reconciliation changed (`store.superseded`)."""
    queries = fetch_dicts(
        con,
        "SELECT q.*, i.topic FROM accountant_queries q LEFT JOIN inquiries i USING (query_id) "
        "WHERE q.engagement_id = ? AND q.status = 'approved' ORDER BY q.query_id",
        [engagement["engagement_id"]],
    )
    if not queries:
        raise NothingToExport(wording.no_approved_query(company))
    _refuse_superseded(con, company, engagement, [q["query_id"] for q in queries])
    issues = []
    for query in queries:
        issue = Issue(query, fetch_dicts(con, _LINES, [query["query_id"]]))
        issue.small = _small(con, issue.lines)
        totals = kind_totals(issue.lines, lambda line: label(line["name"], line["kind"]))
        issue.kinds = [{"label": k, "count": v[0], "value": v[1]} for k, v in totals.items()]
        issues.append(issue)
    return issues

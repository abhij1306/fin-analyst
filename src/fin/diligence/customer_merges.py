"""Duplicate customers (SPEC-22 item 7): `fin customers duplicates`, `fin review ... --merges`.

fin compares the real names behind the customer tokens (`mask_values`), ignoring case,
punctuation and the legal-form words in `LEGAL_FORMS`, and the register's own customer id (not a
placeholder such as "NA", `_is_id`), and the GSTIN the registers or a loaded customer master (a
plain table with a customer and a GSTIN column) give, and
proposes each customer that shares one with another to be merged into the earliest token of its
cluster. The proposal names tokens and the reason only ("same name after normalising", "same
customer id", "same GSTIN"); nothing merges until the user confirms it. A confirmed merge maps the
token to the one it was merged into in every customer view (`customer_merge_map`, read through
`customer_standing` by `sales_lines`); a proposed one is shown beside the unmerged figures
(`concentration_of(true, ...)`). Every proposal and decision is appended to the audit table
`mapping_decisions` (scope 'customer', section 'customer merge').
"""

import re
from typing import Any

import duckdb

from fin.actor import recorded
from fin.audit.errors import CustomerGroupingInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts, remembered_dicts
from fin.diligence.engagement import company_database
from fin.diligence.mask import Masker

LEGAL_FORMS = frozenset(
    {
        "the",
        "pvt",
        "private",
        "ltd",
        "limited",
        "llp",
        "inc",
        "incorporated",
        "corp",
        "corporation",
        "co",
        "company",
        "plc",
        "llc",
    }
)
NO_ID = frozenset({"na", "nil", "none", "null", "tbd", "unregistered", "unknown", "notapplicable"})
SAME_NAME = "same name after normalising"
SAME_ID = "same customer id"
SAME_GSTIN = "same GSTIN"
GSTIN = re.compile(r"\d{2}[0-9A-Z]{13}")
FIN = "fin"

NAMES = """
SELECT c.customer, m.real_value FROM customers c LEFT JOIN mask_values m ON m.token = c.customer
"""
IDS = """
SELECT DISTINCT r.customer, trim(r.customer_id) FROM register_lines r
JOIN source_files s ON s.file_id = r.file_id AND s.status = 'loaded' AND s.kind = 'registers'
WHERE r.kind = 'sales' AND r.customer IS NOT NULL AND nullif(trim(r.customer_id), '') IS NOT NULL
"""
GSTINS = """
SELECT DISTINCT r.customer, r.gstin FROM register_lines r
JOIN source_files s ON s.file_id = r.file_id AND s.status = 'loaded' AND s.kind = 'registers'
WHERE r.kind = 'sales' AND r.customer IS NOT NULL AND r.gstin IS NOT NULL
"""
MASTERS = """
SELECT c.table_name, c.column_name, g.column_name FROM information_schema.columns c
JOIN information_schema.columns g USING (table_schema, table_name)
JOIN table_sheets t ON t.table_name = c.table_name
WHERE c.table_schema = 'plain' AND regexp_matches(g.column_name, '(^|_)gstin(_|$)')
AND NOT regexp_matches(g.column_name, '(^|_)(supplier|seller|vendor|company|our|own)(_|$)')
AND regexp_matches(c.column_name, '(^|_)(customer|cust|client|party)(_|$)')
ORDER BY ALL
"""
LIST = """
WITH sales AS (
    SELECT r.customer, count(*) AS lines FROM register_lines r
    JOIN source_files s ON s.file_id = r.file_id AND s.status = 'loaded'
    WHERE r.kind = 'sales' GROUP BY r.customer
)
SELECT m.*, coalesce(a.lines, 0) AS lines, coalesce(b.lines, 0) AS into_lines
FROM customer_merges m
LEFT JOIN sales a ON a.customer = m.customer
LEFT JOIN sales b ON b.customer = m.into_customer
{where} ORDER BY m.merge_id
"""


def name_key(name: str) -> str:
    """The name compared: lower case, punctuation as spaces, legal-form words left out."""
    words = re.sub(r"[^0-9a-z]+", " ", name.lower()).split()
    return " ".join(word for word in words if word not in LEGAL_FORMS)


def _is_id(customer_id: str) -> bool:
    """Whether a register's customer id names a customer: not what is typed where there is none
    ("NA", "0", "-")."""
    text = re.sub(r"[^0-9a-z]", "", customer_id.lower())
    return bool(text.strip("0")) and text not in NO_ID


def _clusters(links: dict[str, dict[str, set[str]]]) -> list[set[str]]:
    """Customers joined by any shared key (name, customer id or GSTIN), as sets of tokens."""
    parent: dict[str, str] = {}

    def root(token: str) -> str:
        while parent.setdefault(token, token) != token:
            token = parent[token]
        return token

    for members in (m for by_key in links.values() for m in by_key.values()):
        first, *rest = sorted(members)
        for token in rest:
            parent[root(token)] = root(first)
    found: dict[str, set[str]] = {}
    for token in parent:
        found.setdefault(root(token), set()).add(token)
    return [members for members in found.values() if len(members) > 1]


def _links(con: duckdb.DuckDBPyConnection) -> dict[str, dict[str, set[str]]]:
    links: dict[str, dict[str, set[str]]] = {SAME_NAME: {}, SAME_ID: {}}
    for token, real in con.execute(NAMES).fetchall():
        if real and (key := name_key(real)):
            links[SAME_NAME].setdefault(key, set()).add(token)
    known = {token for (token,) in con.execute("SELECT customer FROM customers").fetchall()}
    for token, customer_id in con.execute(IDS).fetchall():
        if token in known and _is_id(customer_id):
            links[SAME_ID].setdefault(customer_id, set()).add(token)
    links[SAME_GSTIN] = _by_gstin(con, known)
    return {
        reason: {key: tokens for key, tokens in by_key.items() if len(tokens) > 1}
        for reason, by_key in links.items()
    }


def _by_gstin(con: duckdb.DuckDBPyConnection, known: set[str]) -> dict[str, set[str]]:
    """GSTIN -> the customers that have it, in the registers or in a customer master, where a
    customer is its token, its name (a master stored before the registers had it) or its id in the
    sales register."""
    of_id: dict[str, set[str]] = {}
    for token, customer_id in con.execute(IDS).fetchall():
        of_id.setdefault(customer_id, set()).add(token)
    pairs = con.execute(GSTINS).fetchall()
    for table, customer, gstin in con.execute(MASTERS).fetchall():
        pairs += con.execute(
            f'SELECT DISTINCT trim("{customer}"::VARCHAR), "{gstin}"::VARCHAR '  # noqa: S608
            f'FROM plain."{table}" WHERE "{customer}" IS NOT NULL AND "{gstin}" IS NOT NULL'
        ).fetchall()
    masker, found = Masker(con, ""), dict[str, set[str]]()
    for customer, gstin in pairs:
        number = re.sub(r"\s", "", gstin).upper()
        if GSTIN.fullmatch(number):
            tokens = {customer, masker.known(customer)}
            tokens |= of_id.get(customer, set()) if _is_id(customer) else set()
            found.setdefault(number, set()).update(tokens & known)
    return found


def _reason(token: str, links: dict[str, dict[str, set[str]]]) -> str:
    found = [r for r, by_key in links.items() if any(token in t for t in by_key.values())]
    return "; ".join(found)


def _record(run: Run, company: str, row: dict[str, Any], decision: str, actor: str) -> None:
    on_request = False
    if decision != "proposed":
        actor, on_request = recorded(actor, decision)
    run.record(
        "mapping_decisions",
        {
            "company": company,
            "statement": None,
            "section": "customer merge",
            "raw_label": row["customer"],
            "account": row["into_customer"],
            "scope": "customer",
            "decision": decision,
            "actor": actor,
            "on_request": on_request,
            "confidence": None,
            "reason": row["reason"],
        },
    )


def find_duplicates(run: Run, company: str) -> list[dict[str, Any]]:
    """Store a proposal for each customer that shares a name key, a customer id or a GSTIN with
    another
    and has no merge row yet (a rejected pair is never proposed again). Returns the new rows."""
    with company_database(run, company, write=True) as con, transaction(con):
        links = _links(con)
        rows = fetch_dicts(con, "SELECT * FROM customer_merges")
        has_row = {r["customer"] for r in rows}
        away = {r["customer"] for r in rows if r["status"] != "rejected"}
        targets = {r["into_customer"] for r in rows if r["status"] != "rejected"}
        added = []
        for members in _clusters(links):
            free = sorted(members - away)
            if not free:
                continue
            into = min((t for t in free if t in targets), default=free[0])
            for token in sorted(members - has_row - {into}):
                row = {"customer": token, "into_customer": into, "reason": _reason(token, links)}
                con.execute(
                    "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
                    "changed_at) VALUES (?, ?, ?, 'proposed', ?, ?)",
                    [token, into, row["reason"], run.run_id, utcnow()],
                )
                _record(run, company, row, "proposed", FIN)
                added.append(row)
        return added


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The merges (only the proposed ones when `open_only`), by id, with each side's sales lines."""
    where = "WHERE m.status = 'proposed'" if open_only else ""
    return remembered_dicts(con, LIST.format(where=where))


def list_merges(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


ALLOWED = {"confirmed": ("proposed", "rejected"), "rejected": ("proposed", "confirmed")}


def _rows(con: duckdb.DuckDBPyConnection, ids: list[int], status: str) -> list[dict[str, Any]]:
    found = {r["merge_id"]: r for r in read(con)}
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise CustomerGroupingInvalid(
            f"no customer merge with id {', '.join(missing)} (`fin review list <co> --merges`)"
        ).with_context(ids=ids)
    refused = [
        f"#{i} is {found[i]['status']}" for i in ids if found[i]["status"] not in ALLOWED[status]
    ]
    if refused:
        raise CustomerGroupingInvalid(f"cannot mark {status}: {', '.join(refused)}").with_context(
            ids=ids
        )
    return [found[i] for i in ids]


def _target(con: duckdb.DuckDBPyConnection, token: str) -> str:
    row = con.execute(
        "SELECT into_customer FROM customer_merge_map WHERE customer = ?", [token]
    ).fetchone()
    return token if row is None else row[0]


def decide(
    run: Run, company: str, ids: list[int], status: str, *, actor: str
) -> list[dict[str, Any]]:
    """The user's decision on merges, all or nothing. A merge keeps the pair the user decided;
    `customer_merge_map` follows a chain (a merge into a customer merged since) to its end, so
    rejecting a confirmed merge undoes exactly that one and every other decision stands. E880 for
    an unknown id, a decision its status does not allow, or a confirmation that would merge a
    customer into itself through a chain."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        rows = _rows(con, ids, status)
        for row in rows:
            if status == "confirmed" and _target(con, row["into_customer"]) == row["customer"]:
                raise CustomerGroupingInvalid(
                    f"merge #{row['merge_id']}: {row['customer']} would be merged into itself "
                    f"through {row['into_customer']}"
                ).with_context(merge_id=row["merge_id"])
            con.execute(
                "UPDATE customer_merges SET status = ?, run_id = ?, changed_at = ? "
                "WHERE merge_id = ?",
                [status, run.run_id, utcnow(), row["merge_id"]],
            )
            _record(run, company, row, status, actor)
        return [r for r in read(con) if r["merge_id"] in ids]


def format_merge(row: dict[str, Any]) -> str:
    return (
        f"merge #{row['merge_id']} [{row['status']}] {row['customer']} "
        f"({row['lines']} sales lines) into {row['into_customer']} "
        f"({row['into_lines']} sales lines): {row['reason']}"
    )

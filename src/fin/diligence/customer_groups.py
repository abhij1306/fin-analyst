"""Customer groups (SPEC-22 item 7): `fin customers group`, `fin review ... --groups`.

Claude proposes a parent group for a customer from what it read (a contract, a disclosure), as
{customer, group, confidence, reason, source}: `customer` a token, `group` the parent's name as
read or a group token fin already has. fin masks the name at once: it is stored in `mask_values`
(kind `group`) and the proposal holds its token (`GROUP-0001`), so no output names it. A reason or
source that names a masked name (a customer, a vendor, a group) is refused, as it would show the
name. Nothing counts until the user confirms it; `group_concentration` reads confirmed groups only,
on the merged customers. Every proposal and decision is appended to `mapping_decisions` (scope
'customer', section 'customer group').
"""

import re
from typing import Any

import duckdb

from fin.actor import CLAUDE, recorded
from fin.audit.errors import CustomerGroupingInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import remembered_dicts
from fin.diligence.engagement import company_database
from fin.diligence.mask import GROUP, Masker, Parties
from fin.extract.profiles import norm

FIELDS = ("customer", "group", "confidence", "reason", "source")
TOKEN = re.compile(r"[A-Z]+-\d{4,}")
LIST = """
SELECT g.*, (
    SELECT list(o.customer ORDER BY o.customer) FROM customer_groups o
    WHERE o.group_token = g.group_token AND o.customer <> g.customer AND o.status <> 'rejected'
) AS others
FROM customer_groups g"""
ORDER = "ORDER BY g.group_link_id"


def _check_text(what: str, field: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CustomerGroupingInvalid(f"{what}: {field!r} must be text")
    return value.strip()


def _names_in(text: str, names: list[str]) -> bool:
    lowered = " ".join(text.split()).casefold()
    return any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", lowered) for name in names)


class _Check:
    """What a proposal is checked against, read once per command."""

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.customers = {t for (t,) in con.execute("SELECT customer FROM customers").fetchall()}
        self.merged = dict(
            con.execute("SELECT customer, into_customer FROM customer_merge_map").fetchall()
        )
        self.groups = dict(
            con.execute(
                "SELECT token, match_key FROM mask_values WHERE kind = ?", [GROUP]
            ).fetchall()
        )
        self.confirmed = {
            t
            for (t,) in con.execute(
                "SELECT customer FROM customer_groups WHERE status = 'confirmed'"
            ).fetchall()
        }
        self.parties = Parties(con)

    def proposal(self, number: int, proposal: Any, seen: set[str]) -> None:
        what = f"proposal {number}"
        if not isinstance(proposal, dict) or any(f not in proposal for f in FIELDS):
            raise CustomerGroupingInvalid(f"{what}: expected an object with {', '.join(FIELDS)}")
        self._customer(what, proposal["customer"], seen)
        confidence = proposal["confidence"]
        if isinstance(confidence, bool) or not isinstance(confidence, int | float):
            raise CustomerGroupingInvalid(f"{what}: confidence must be a number from 0 to 1")
        if not 0 <= confidence <= 1:
            raise CustomerGroupingInvalid(f"{what}: confidence must be from 0 to 1")
        group = _check_text(what, "group", proposal["group"])
        if TOKEN.fullmatch(group) and group not in self.groups:
            raise CustomerGroupingInvalid(f"{what}: fin has no group {group}")
        names = list(self.groups.values())
        if not TOKEN.fullmatch(group):
            names.append(norm(group))
        for field in ("reason", "source"):
            text = _check_text(what, field, proposal[field])
            if _names_in(text, names) or self.parties.find(text):
                raise CustomerGroupingInvalid(
                    f"{what}: the {field} names a masked name (not printed); say what the source "
                    "shows without it, or by token: `Same promoter as CUST-0001`, `Vendor list, "
                    "Remarks column`"
                )

    def _customer(self, what: str, customer: Any, seen: set[str]) -> None:
        if customer not in self.customers:
            shown = customer if isinstance(customer, str) and TOKEN.fullmatch(customer) else "it"
            raise CustomerGroupingInvalid(
                f"{what}: {shown} is not a customer of a loaded sales register (a token such as "
                "CUST-0001: `fin map customers <co>`)"
            )
        if customer in self.merged:
            raise CustomerGroupingInvalid(
                f"{what}: {customer} is merged into {self.merged[customer]}; propose that one"
            )
        if customer in self.confirmed or customer in seen:
            raise CustomerGroupingInvalid(
                f"{what}: {customer} already has a confirmed group or is proposed twice; only "
                "the user changes a confirmed one (`fin review reject <co> <id> --groups`)"
            )
        seen.add(customer)


def _record(run: Run, company: str, row: dict[str, Any], decision: str, actor: str) -> None:
    actor, on_request = recorded(actor, decision)
    run.record(
        "mapping_decisions",
        {
            "company": company,
            "statement": None,
            "section": "customer group",
            "raw_label": row["customer"],
            "account": row["group_token"],
            "scope": "customer",
            "decision": decision,
            "actor": actor,
            "on_request": on_request,
            "confidence": row["confidence"],
            "reason": row["reason"],
        },
    )


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's group proposals, all or nothing (E880 stores none). A customer proposed
    before, or rejected, gets the new proposal. Returns how many were stored."""
    with company_database(run, company, write=True) as con, transaction(con):
        check, seen = _Check(con), set()
        for number, proposal in enumerate(proposals, start=1):
            check.proposal(number, proposal, seen)
        masker = Masker(con, run.run_id)
        for p in proposals:
            group = p["group"].strip()
            token = group if TOKEN.fullmatch(group) else masker.token(GROUP, group)
            row = {
                "customer": p["customer"],
                "group_token": token,
                "confidence": float(p["confidence"]),
                "reason": p["reason"].strip(),
            }
            con.execute(
                "INSERT INTO customer_groups (customer, group_token, status, confidence, reason, "
                "source, run_id, changed_at) VALUES (?, ?, 'proposed', ?, ?, ?, ?, ?) "
                "ON CONFLICT (customer) DO UPDATE SET group_token = excluded.group_token, "
                "status = 'proposed', confidence = excluded.confidence, reason = excluded.reason, "
                "source = excluded.source, run_id = excluded.run_id, "
                "changed_at = excluded.changed_at",
                [
                    row["customer"],
                    token,
                    row["confidence"],
                    row["reason"],
                    p["source"].strip(),
                    run.run_id,
                    utcnow(),
                ],
            )
            _record(run, company, row, "proposed", CLAUDE)
    return len(proposals)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The group links (only the proposed ones when `open_only`), by id, with the group's other
    members (confirmed or proposed)."""
    return remembered_dicts(
        con, f"{LIST} WHERE g.status = 'proposed' {ORDER}" if open_only else f"{LIST} {ORDER}"
    )


def list_groups(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


ALLOWED = {"confirmed": ("proposed", "rejected"), "rejected": ("proposed", "confirmed")}


def decide(
    run: Run, company: str, ids: list[int], status: str, *, actor: str
) -> list[dict[str, Any]]:
    """The user's decision on group links, all or nothing. E880 for an unknown id or a decision
    its status does not allow."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        found = {r["group_link_id"]: r for r in read(con)}
        missing = [str(i) for i in ids if i not in found]
        if missing:
            raise CustomerGroupingInvalid(
                f"no customer group link with id {', '.join(missing)} "
                "(`fin review list <co> --groups`)"
            ).with_context(ids=ids)
        refused = [
            f"#{i} is {found[i]['status']}"
            for i in ids
            if found[i]["status"] not in ALLOWED[status]
        ]
        if status == "confirmed":
            merged = {
                c for (c,) in con.execute("SELECT customer FROM customer_merge_map").fetchall()
            }
            refused += [
                f"#{i} is for {found[i]['customer']}, merged into another customer since"
                for i in ids
                if found[i]["customer"] in merged
            ]
        if refused:
            raise CustomerGroupingInvalid(
                f"cannot mark {status}: {', '.join(refused)}"
            ).with_context(ids=ids)
        for i in ids:
            con.execute(
                "UPDATE customer_groups SET status = ?, run_id = ?, changed_at = ? "
                "WHERE group_link_id = ?",
                [status, run.run_id, utcnow(), i],
            )
            _record(run, company, found[i], status, actor)
        return [r for r in read(con) if r["group_link_id"] in ids]


def grouped_with(row: dict[str, Any]) -> str:
    """The group's other members ("" when the customer is its first)."""
    return ", ".join(row["others"] or [])


def reason_and_source(row: dict[str, Any]) -> str:
    return f"{row['reason']}; source: {row['source']}"


def format_group(row: dict[str, Any]) -> str:
    line = f"group link #{row['group_link_id']} [{row['status']}] {row['customer']} -> "
    line += f"{row['group_token']} (with {grouped_with(row) or 'no other customer yet'})"
    if row["status"] != "confirmed":
        line += f" (confidence {row['confidence']}): {reason_and_source(row)}"
    return line

"""Revenue classes (SPEC-22 item 4; `fin map products`, `fin review ... --products`), for revenue by
class and the recurring retention basis.

A registers load adds the products of its sales lines (as filed) to `product_classes`
(db/schema/diligence_analytics.sql) as pending (`sync`). Claude proposes a class for each from what
the lines say (product, order type, service type, Purchase Id) (`propose`); nothing is applied. The
user confirms (`confirm`, `--class` to choose another) or rejects (`reject`) them in review; fin
never confirms one on its own. A proposed class counts as provisional in `revenue_by_class` and the
recurring basis, a product with neither is `unmapped`, never guessed.

Every proposal and decision is appended to the audit table `mapping_decisions` (scope 'product').
"""

from typing import Any

import duckdb

from fin.actor import CLAUDE, recorded
from fin.audit.errors import ProductClassInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database
from fin.map.review import LOW_CONFIDENCE

CLASSES = ("recurring", "own_service", "resale", "hardware", "one_time", "incentive")


def sync(con: duckdb.DuckDBPyConnection, run_id: str) -> int:
    """Add the products of the loaded sales registers that are not in `product_classes` yet, as
    pending, in the order they first appear. Returns how many were added."""
    added = con.execute(
        "INSERT INTO product_classes (product, status, run_id, changed_at) SELECT r.product, "
        "'pending', ?, ? FROM register_lines r JOIN source_files s ON s.file_id = r.file_id "
        "WHERE s.status = 'loaded' AND s.kind = 'registers' AND r.kind = 'sales' "
        "AND r.product IS NOT NULL AND r.product NOT IN (SELECT product FROM product_classes) "
        'GROUP BY r.product ORDER BY min(r.file_id), min(r."row") RETURNING product_class_id',
        [run_id, utcnow()],
    ).fetchall()
    return len(added)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The products (only those waiting for a decision when `open_only`), by id, with what the
    loaded sales lines say about them: lines, revenue, order types, service types and how many
    lines carry a Purchase Id."""
    return fetch_dicts(
        con,
        "SELECT k.*, count(r.product) AS lines, coalesce(sum(r.amount_inr), 0) AS revenue, "
        "list(DISTINCT r.order_type) FILTER (WHERE r.order_type IS NOT NULL) AS order_types, "
        "list(DISTINCT r.service_type) FILTER (WHERE r.service_type IS NOT NULL) AS service_types, "
        "count(r.purchase_id) AS purchase_ids "
        "FROM product_classes k LEFT JOIN (SELECT l.* FROM register_lines l JOIN source_files s "
        "ON s.file_id = l.file_id AND s.status = 'loaded' WHERE l.kind = 'sales') r "
        "ON r.product = k.product WHERE NOT ? OR k.status IN ('pending', 'proposed') "
        "GROUP BY ALL ORDER BY k.product_class_id",
        [open_only],
    )


def list_products(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


def _decide(run: Run, company: str, row: dict[str, Any], decision: str, actor: str) -> None:
    actor, on_request = recorded(actor, decision)
    run.record(
        "mapping_decisions",
        {
            "company": company,
            "statement": None,
            "section": "revenue class",
            "raw_label": row["product"],
            "account": row["class"],
            "scope": "product",
            "decision": decision,
            "actor": actor,
            "on_request": on_request,
            "confidence": row["confidence"],
            "reason": row["reason"],
        },
    )


def check_class(value: Any, what: str) -> str:
    """The class as stored. E877 for anything but one of CLASSES."""
    if not isinstance(value, str) or value.strip() not in CLASSES:
        raise ProductClassInvalid(
            f"{what}: class must be one of {', '.join(CLASSES)}"
        ).with_context(value=str(value)[:40])
    return value.strip()


def _check_proposal(number: int, proposal: Any, known: dict[str, dict[str, Any]]) -> None:
    what = f"proposal {number}"
    if not isinstance(proposal, dict):
        raise ProductClassInvalid(
            f"{what}: expected an object with product, class, confidence, reason"
        )
    for field in ("product", "class", "confidence", "reason"):
        if field not in proposal:
            raise ProductClassInvalid(f"{what}: missing {field!r}")
    if not isinstance(proposal["reason"], str) or not proposal["reason"].strip():
        raise ProductClassInvalid(f"{what}: 'reason' must say why, as text")
    confidence = proposal["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, int | float):
        raise ProductClassInvalid(f"{what}: confidence must be a number from 0 to 1")
    if not 0 <= confidence <= 1:
        raise ProductClassInvalid(f"{what}: confidence must be from 0 to 1")
    check_class(proposal["class"], what)
    row = known.get(proposal["product"]) if isinstance(proposal["product"], str) else None
    if row is None:
        raise ProductClassInvalid(
            f"{what}: {str(proposal['product'])[:60]!r} is not a product of a loaded sales "
            "register (`fin map products <company>` lists them as filed)"
        )
    if row["status"] == "confirmed":
        raise ProductClassInvalid(
            f"{what}: {row['product']!r} is confirmed as {row['class']}; only the user changes it "
            "(`fin review confirm <company> <id> --products --class <class>`)"
        )


def _by_product(con: duckdb.DuckDBPyConnection) -> dict[str, dict[str, Any]]:
    return {row["product"]: row for row in fetch_dicts(con, "SELECT * FROM product_classes")}


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({product, class, confidence, reason}); nothing is confirmed. All or
    nothing: a bad proposal (E877) stores none. Returns how many were stored."""
    with company_database(run, company, write=True) as con, transaction(con):
        known = _by_product(con)
        seen: set[str] = set()
        for number, proposal in enumerate(proposals, start=1):
            _check_proposal(number, proposal, known)
            if proposal["product"] in seen:
                raise ProductClassInvalid(
                    f"proposal {number}: {proposal['product'][:60]!r} is proposed twice"
                )
            seen.add(proposal["product"])
        for proposal in proposals:
            row = known[proposal["product"]]
            row.update(
                status="proposed",
                confidence=float(proposal["confidence"]),
                reason=proposal["reason"],
            )
            row["class"] = proposal["class"].strip()
            con.execute(
                "UPDATE product_classes SET status = 'proposed', class = ?, confidence = ?, "
                "reason = ?, run_id = ?, changed_at = ? WHERE product_class_id = ?",
                [
                    row["class"],
                    row["confidence"],
                    row["reason"],
                    run.run_id,
                    utcnow(),
                    row["product_class_id"],
                ],
            )
            _decide(run, company, row, "proposed", CLAUDE)
            if row["confidence"] < LOW_CONFIDENCE:
                run.event(
                    "map",
                    f"product {row['product']!r} proposed as {row['class']} with confidence "
                    f"{row['confidence']}: low, review it",
                    level="warning",
                    code="E302",
                    context={"company": company, "product_class_id": row["product_class_id"]},
                )
    return len(proposals)


def _rows(con: duckdb.DuckDBPyConnection, ids: list[int]) -> list[dict[str, Any]]:
    """The products with these ids, in the order given. E877 for an unknown id."""
    found = {
        row["product_class_id"]: row
        for row in fetch_dicts(
            con,
            "SELECT * FROM product_classes WHERE list_contains(?::INTEGER[], product_class_id)",
            [ids],
        )
    }
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise ProductClassInvalid(
            f"no product with id {', '.join(missing)} (`fin map products`)"
        ).with_context(ids=",".join(missing))
    return [found[i] for i in ids]


def confirm(
    run: Run, company: str, ids: list[int], chosen: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the products' proposed classes (or `chosen` instead), all or nothing. E877 for an
    unknown id, a class fin does not know, or a product with no proposal and no class given."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        rows = _rows(con, ids)
        picked = {}
        for row in rows:
            what = f"product #{row['product_class_id']}"
            value = chosen if chosen is not None else row["class"]
            if value is None:
                raise ProductClassInvalid(
                    f"{what} has no proposed class; give one with --class ({', '.join(CLASSES)})"
                )
            picked[row["product_class_id"]] = check_class(value, what)
        for row in rows:
            value = picked[row["product_class_id"]]
            edited = value != row["class"]
            row["class"] = value
            con.execute(
                "UPDATE product_classes SET status = 'confirmed', class = ?, run_id = ?, "
                "changed_at = ? WHERE product_class_id = ?",
                [value, run.run_id, utcnow(), row["product_class_id"]],
            )
            _decide(run, company, row, "edited" if edited else "confirmed", actor)
        return _rows(con, ids)


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the products' proposals, all or nothing (E877 for an unknown id). A rejected product
    is unmapped until a new proposal is confirmed."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        rows = _rows(con, ids)
        for row in rows:
            con.execute(
                "UPDATE product_classes SET status = 'rejected', class = NULL, run_id = ?, "
                "changed_at = ? WHERE product_class_id = ?",
                [run.run_id, utcnow(), row["product_class_id"]],
            )
            _decide(run, company, row, "rejected", actor)
        return _rows(con, ids)


def sold_as(row: dict[str, Any]) -> str:
    """What the loaded sales lines say about the product: its order types, its service types and
    how many lines carry a Purchase Id ("" when they say nothing)."""
    said = [
        f"order type {', '.join(row['order_types'])}" if row.get("order_types") else "",
        f"service type {', '.join(row['service_types'])}" if row.get("service_types") else "",
        f"{row['purchase_ids']} with a Purchase Id" if row.get("purchase_ids") else "",
    ]
    return "; ".join(part for part in said if part)


def format_product(row: dict[str, Any]) -> str:
    line = f"product #{row['product_class_id']} [{row['status']}] {row['product']!r}"
    line += f": {row.get('lines', 0)} sales lines"
    if detail := sold_as(row):
        line += f" ({detail})"
    if row["class"]:
        line += f" -> {row['class']}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

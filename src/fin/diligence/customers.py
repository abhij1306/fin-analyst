"""Customer sectors (`fin map customers`; `fin review ... --customers`), for the sector mix.

A registers load adds its sales customers (tokens) to `customers`
(db/schema/diligence_analytics.sql) as pending (`sync`). Claude proposes a sector for each
(`propose`); nothing is applied. The user confirms (`confirm`, `--sector` to choose another) or
rejects (`reject`) them in review (`fin.diligence.mapping_table`, scope 'customer'); fin never
confirms one on its own. The user may instead mark one as not a customer (`mark_non_customers`,
`--non-customer`: a rebate or incentive booked as a sale), which leaves it out of retention,
cohorts, concentration and counts. Only confirmed sectors count in `sector_mix`: the other
customers are 'unmapped', never guessed. Claude sees tokens only: it proposes from what the
customer bought (products, order types), never a name.
"""

from collections import Counter
from dataclasses import dataclass
from typing import Any

import duckdb

from fin import wording
from fin.audit.errors import CustomerMappingInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import remembered_dicts
from fin.diligence import mapping_table
from fin.diligence.engagement import company_database

UNMAPPED = "unmapped"
NON_CUSTOMER = "non_customer"


def sync(con: duckdb.DuckDBPyConnection, run_id: str) -> int:
    """Add the customers of the loaded sales registers that are not in `customers` yet, as pending,
    in the order they first appear. Returns how many were added."""
    added = con.execute(
        "INSERT INTO customers (customer, status, run_id, changed_at) SELECT r.customer, "
        "'pending', ?, ? FROM register_lines r JOIN source_files s ON s.file_id = r.file_id "
        "WHERE s.status = 'loaded' AND s.kind = 'registers' AND r.kind = 'sales' "
        "AND r.customer IS NOT NULL AND r.customer NOT IN (SELECT customer FROM customers) "
        'GROUP BY r.customer ORDER BY min(r.file_id), min(r."row") RETURNING customer_id',
        [run_id, utcnow()],
    ).fetchall()
    return len(added)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The customers (only those waiting for a decision when `open_only`), by id, with what they
    bought: revenue in the loaded sales registers and up to three products by revenue."""
    where = "WHERE c.status IN ('pending', 'proposed')" if open_only else ""
    return remembered_dicts(
        con,
        "SELECT c.*, coalesce(sum(r.amount_inr), 0) AS revenue, count(r.customer) AS lines, "
        "list(DISTINCT r.product ORDER BY r.product) FILTER (WHERE r.product IS NOT NULL) "
        "AS products "
        "FROM customers c LEFT JOIN (SELECT l.* FROM register_lines l JOIN source_files s "
        "ON s.file_id = l.file_id AND s.status = 'loaded' WHERE l.kind = 'sales') r "
        f"ON r.customer = c.customer {where} GROUP BY ALL ORDER BY c.customer_id",
    )


def list_customers(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


def check_sector(sector: Any, what: str) -> str:
    """The sector as stored (trimmed). E868 when it is not text, empty, or the label for none."""
    if not isinstance(sector, str) or not sector.strip():
        raise CustomerMappingInvalid(f"{what}: sector must be text, such as 'Banking'")
    if sector.strip().lower() == UNMAPPED:
        raise CustomerMappingInvalid(
            f"{what}: {UNMAPPED!r} is what fin calls a customer with no sector"
        )
    if sector.strip().lower() == NON_CUSTOMER:
        raise CustomerMappingInvalid(
            f"{what}: mark a non-customer with `fin review confirm <company> <ids> --customers "
            "--non-customer`, not as a sector"
        )
    return sector.strip()


SPEC = mapping_table.Spec(
    table="customers",
    id_col="customer_id",
    label_col="customer",
    value_col="sector",
    fields=("customer", "sector"),
    noun="customer",
    section="customer sector",
    scope="customer",
    error=CustomerMappingInvalid,
    source=(
        "a customer of a loaded sales register (`fin map customers <company>`; customers are "
        "tokens such as CUST-0001)"
    ),
    change="--customers --sector <sector>",
    unknown=lambda ids: f"no customer with id {ids} (`fin map customers`)",
    no_value=lambda i: wording.no_proposed_sector(f"customer #{i}"),
)


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({customer, sector, confidence, reason}); nothing is confirmed. All
    or nothing: a bad proposal (E868) stores none. Returns how many were stored."""
    return mapping_table.propose(run, company, SPEC, proposals, check_sector)


ID = r"(customer|cust|client|party|debtor)s?_?(id|code|no|number)"
INDUSTRY = r"(industry|sector|vertical)(_name|_type)?|customer_(industry|sector)"
_MASTERS = """
SELECT t.table_name, f.file_name, max(c.column_name) FILTER (WHERE regexp_full_match(
    c.column_name, $id)) AS id, max(c.column_name) FILTER (WHERE regexp_full_match(
    c.column_name, $industry)) AS industry
FROM table_sheets t JOIN table_files f USING (file_id)
JOIN information_schema.columns c ON c.table_schema = 'plain' AND c.table_name = t.table_name
GROUP BY ALL HAVING id IS NOT NULL AND industry IS NOT NULL ORDER BY 1
"""


@dataclass(frozen=True)
class Master:
    """What the company's own customer master says: each waiting customer's industry as filed."""

    file: str
    column: str
    sectors: dict[str, str]


def from_master(con: duckdb.DuckDBPyConnection) -> Master | None:
    """The plain table that names an industry for most customers with no sector yet, matched on the
    customer id the sales registers print; None when no table has both columns. A customer it gives
    two industries is left out."""
    best: Master | None = None
    for table, file, id_col, industry in con.execute(
        _MASTERS, {"id": ID, "industry": INDUSTRY}
    ).fetchall():
        rows = con.execute(
            f'SELECT c.customer, min(trim(m."{industry}"::VARCHAR)) FROM customers c '
            "JOIN register_lines r ON r.customer = c.customer AND r.kind = 'sales' "
            "JOIN source_files s ON s.file_id = r.file_id AND s.status = 'loaded' "
            f'JOIN plain."{table}" m ON m."{id_col}"::VARCHAR = r.customer_id '
            "WHERE c.status = 'pending' AND regexp_matches(m."
            f"\"{industry}\"::VARCHAR, '[A-Za-z]{{3}}') "
            f'AND lower(trim(m."{industry}"::VARCHAR)) NOT IN (?, ?) GROUP BY 1 '
            f'HAVING count(DISTINCT trim(m."{industry}"::VARCHAR)) = 1 ORDER BY 1',
            [UNMAPPED, NON_CUSTOMER],
        ).fetchall()
        if rows and (best is None or len(rows) > len(best.sectors)):
            best = Master(file, industry, dict(rows))
    return best


def propose_from_master(run: Run, company: str) -> tuple[int, Master | None]:
    """Propose for each waiting customer the industry the company's customer master prints."""
    with company_database(run, company) as con:
        master = from_master(con)
    if master is None:
        return 0, None
    said = f"{master.column} in {master.file}"
    return propose(run, company, [
        {"customer": customer, "sector": sector, "confidence": 0.95, "reason": said}
        for customer, sector in master.sectors.items()
    ]), master  # fmt: skip


LARGEST = 15


def waiting_text(company: str, rows: list[dict[str, Any]], master: Master | None) -> list[str]:
    """The customers with no sector yet: what the customer master names, else the largest by
    revenue with what they bought; then how many proposals wait for the user."""
    left = [r for r in rows if r["sector"] is None]
    out = [f"{len(left)} customers wait for a sector"] if left else []
    if master is not None:
        kinds = Counter(master.sectors.values())
        out.append(
            f"{master.file} names an industry (column {master.column}) for "
            f"{len(master.sectors)}: {', '.join(f'{k} {n}' for k, n in kinds.most_common())}"
        )
        out.append(f"  propose them all: `fin map customers {company} --from-master`")
    elif left:
        top = sorted(left, key=lambda r: -r["revenue"])[:LARGEST]
        out.append("no loaded table names their industry; the largest by revenue:")
        out += [
            f"  {r['customer']} Rs {r['revenue']:,.0f}: {products(r) or 'no product'}" for r in top
        ]
        if len(left) > len(top):
            out.append(f"  and {len(left) - len(top)} more (`--full` lists every one)")
    proposed = len(rows) - len(left)
    if proposed:
        out.append(f"{proposed} proposed, waiting for the user (`fin review list --customers`)")
    return out or ["no customers waiting"]


def confirm(
    run: Run, company: str, ids: list[int], sector: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the customers' proposed sectors (or `sector` instead), all or nothing; a confirmed
    sector makes a non-customer a customer again. E868 for an unknown id, or a customer with no
    proposal and no `sector`."""
    return mapping_table.confirm(
        run, company, SPEC, ids, sector, actor=actor, check=check_sector,
        extra=lambda _: {"non_customer": False},
    )  # fmt: skip


def mark_non_customers(
    run: Run, company: str, ids: list[int], *, actor: str
) -> list[dict[str, Any]]:
    """The user's decision that these register "customers" are not customers (a rebate or an
    incentive booked as a sale): confirmed as non-customers, left out of retention, cohorts,
    concentration and counts and shown on their own line (segment `non_customer`). All or
    nothing; E868 for an unknown id. Confirming a sector later makes one a customer again."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        for row in mapping_table.rows(con, SPEC, ids):
            con.execute(
                "UPDATE customers SET status = 'confirmed', non_customer = true, run_id = ?, "
                "changed_at = ? WHERE customer_id = ?",
                [run.run_id, utcnow(), row["customer_id"]],
            )
            decided = row | {"sector": NON_CUSTOMER}
            mapping_table.decide(run, company, SPEC, decided, "confirmed", actor)
        return mapping_table.rows(con, SPEC, ids)


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the customers' proposals, all or nothing (E868 for an unknown id). A rejected customer
    is unmapped until a new proposal is confirmed."""
    return mapping_table.reject(run, company, SPEC, ids, actor=actor)


PRODUCTS = 3


def products(row: dict[str, Any]) -> str:
    """The first products the customer bought in the loaded sales registers ("" for none)."""
    bought = row["products"] or []
    more = f" and {len(bought) - PRODUCTS} more" if len(bought) > PRODUCTS else ""
    return ", ".join(bought[:PRODUCTS]) + more


def proposed_sector(row: dict[str, Any]) -> str:
    """The customer's sector, "not a customer" for one the user marked so, "" for none yet."""
    return "not a customer" if row.get("non_customer") else row["sector"] or ""


def format_customer(row: dict[str, Any]) -> str:
    line = f"customer #{row['customer_id']} [{row['status']}] {row['customer']}"
    line += f": {row['lines']} sales lines ({products(row) or 'no product'})"
    if row.get("non_customer"):
        left_out = "left out of retention, cohorts and concentration"
        return line + f" -> {proposed_sector(row)} ({left_out})"
    if row["sector"]:
        line += f" -> {row['sector']}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

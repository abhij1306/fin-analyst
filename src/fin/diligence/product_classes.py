"""Revenue classes (SPEC-22 item 4; `fin map products`, `fin review ... --products`), for revenue by
class, and whether each product recurs, for the run-rate and the recurring retention bases: a resold
subscription is `resale` and recurring, an own hosted service `own_service` and recurring, goods the
company makes `manufactured` and not recurring.

A registers load adds the products of its sales lines (as filed) to `product_classes`
(db/schema/diligence_analytics.sql) as pending (`sync`). Claude proposes a class for each from what
the lines say (product, order type, service type, Purchase Id) (`propose`), for one product, a name
pattern (`*`: any text) or a stock group of the loaded stock register; nothing is applied. The
user confirms (`confirm`, `--class` to choose another) or rejects (`reject`) them in review
(`fin.diligence.mapping_table`, scope 'product'); fin never confirms one on its own. A proposed
class counts as provisional in `revenue_by_class` and the recurring basis, a product with neither
is `unmapped`, never guessed.
"""

import re
from fnmatch import fnmatchcase
from typing import Any

import duckdb

from fin.audit.errors import ProductClassInvalid
from fin.audit.logger import Run
from fin.db.conn import utcnow
from fin.db.rows import remembered_dicts
from fin.diligence import mapping_table
from fin.diligence.engagement import company_database
from fin.extract.profiles import norm
from fin.output.listed import few

CLASSES = ("own_service", "resale", "hardware", "one_time", "incentive", "manufactured")
MANY = ("group", "pattern", "stock_group")
SHOWN = "* EXCLUDE (own_goods) REPLACE (revenue_class(class, own_goods) AS class)"
"""A product's row with its class as fin names it: goods the company makes are stored as `one_time`
with `own_goods`, which a database made before that class can hold."""
NAMED = 8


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
    return remembered_dicts(
        con,
        f"SELECT k.{SHOWN}, count(r.product) AS lines, coalesce(sum(r.amount_inr), 0) AS revenue, "  # noqa: S608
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


def check_class(value: Any, what: str) -> str:
    """The class as stored. E877 for anything but one of CLASSES."""
    if not isinstance(value, str) or value.strip() not in CLASSES:
        raise ProductClassInvalid(
            f"{what}: class must be one of {', '.join(CLASSES)}"
        ).with_context(value=str(value)[:40])
    return value.strip()


def _stored(value: str) -> dict[str, Any]:
    own_goods = value == "manufactured"
    return {"class": "one_time" if own_goods else value, "own_goods": own_goods}


SPEC = mapping_table.Spec(
    table="product_classes",
    id_col="product_class_id",
    label_col="product",
    value_col="class",
    fields=("product", "class"),
    noun="product",
    section="revenue class",
    scope="product",
    error=ProductClassInvalid,
    source=(
        "a product of a loaded sales register (`fin map products <company>` lists them as filed)"
    ),
    change="--products --class <class> --recurring|--not-recurring",
    unknown=lambda ids: f"no product with id {ids} (`fin map products`)",
    no_value=lambda i: (
        f"product #{i} has no proposed class; give one with --class ({', '.join(CLASSES)})"
    ),
    reason_needed=True,
    flag="recurring",
    reject_clears=("class", "recurring", "own_goods"),
    select=f"SELECT {SHOWN} FROM product_classes",  # noqa: S608
    stored=_stored,
)


DOCUMENT = re.compile(r"invoice|\bnote\b", re.IGNORECASE)
CODE = re.compile(r"[-/ ]*(?:\([^)]*\)|\S*\d\S*)\s*$")


def family(row: dict[str, Any]) -> str:
    """What a product is listed and proposed with: the service types of its lines, else its name
    without the code or size at its end (`Gear Blank C44`: Gear Blank)."""
    if row.get("service_types"):
        return " / ".join(row["service_types"])
    name = row["product"]
    while (cut := CODE.sub("", name)) not in (name, ""):
        name = cut
    return name


def _family_line(name: str, some: list[dict[str, Any]], full: bool) -> str:
    """One family: how many products and lines, what they have in common, and their names when
    `full` or when it is a family of service types."""
    lines, bought = (sum(r[k] for r in some) for k in ("lines", "purchase_ids"))
    types = sorted({t for r in some for t in r["order_types"] or [] if not DOCUMENT.search(t)})
    said = [f"{len(some)} products" if len(some) > 1 else "1 product", f"{lines} lines"]
    said += [f"{bought} with a Purchase Id"] if bought else []
    said += [f"order type {', '.join(types)}"] if types else []
    line = f"{name} ({', '.join(said)})"
    names = [r["product"] for r in some]
    if full:
        return f"{line}: {'; '.join(names)}"
    return f"{line}: {few(names, NAMED)}" if some[0].get("service_types") else line


def by_family(rows: list[dict[str, Any]], full: bool) -> list[str]:
    """The products with no class proposed yet, a line per `family`, the largest first; then how
    many proposals wait for the user."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["class"] is None:
            groups.setdefault(family(row), []).append(row)
    largest_first = sorted(groups.items(), key=lambda g: -sum(r["revenue"] for r in g[1]))
    out = [_family_line(name, some, full) for name, some in largest_first]
    proposed = sum(1 for r in rows if r["class"] is not None)
    if out:
        out.append("propose {group or product, class, recurring, confidence, reason}")
    if proposed:
        out.append(f"{proposed} proposed, waiting for the user (`fin review list --products`)")
    return out or ["no products waiting"]


def _each_product(
    con: duckdb.DuckDBPyConnection, proposals: list[Any], families: dict[str, str]
) -> list[Any]:
    """The proposals, one with a `group` (`families`), a `pattern` or a `stock_group` as one per
    product it covers: those not confirmed that no proposal names and no earlier one covers.
    E877 when none."""
    named = {str(p["product"]) for p in proposals if isinstance(p, dict) and "product" in p}
    left = [
        name
        for (name,) in con.execute(
            "SELECT product FROM product_classes WHERE status <> 'confirmed' "
            "ORDER BY product_class_id"
        ).fetchall()
        if name not in named
    ]
    out: list[Any] = []
    for number, proposal in enumerate(proposals, start=1):
        by = [k for k in MANY if isinstance(proposal, dict) and k in proposal]
        if not by:
            out.append(proposal)
            continue
        if len(by) > 1 or "product" in proposal or not isinstance(proposal[by[0]], str):
            raise ProductClassInvalid(
                f"proposal {number}: give one of product, group, pattern or stock_group, as text"
            )
        value = proposal[by[0]]
        if by[0] == "group":
            covered = [name for name in left if families.get(name) == value]
        else:
            covered = _covered(con, left, by[0], value)
        if not covered:
            raise ProductClassInvalid(
                f"proposal {number}: no product without a decision has the {by[0]} {value[:60]!r}"
            )
        left = [name for name in left if name not in covered]
        rest = {k: v for k, v in proposal.items() if k != by[0]}
        out += [{"product": name, **rest} for name in covered]
    return out


def _covered(con: duckdb.DuckDBPyConnection, names: list[str], by: str, value: str) -> list[str]:
    if by == "pattern":
        return [name for name in names if fnmatchcase(name.lower(), value.lower())]
    items = {
        norm(item)
        for (item,) in con.execute(
            "SELECT DISTINCT l.item FROM stock_lines l JOIN source_files f USING (file_id) "
            "WHERE f.status = 'loaded' AND lower(trim(l.stock_group)) = lower(trim(?))",
            [value],
        ).fetchall()
    }
    return [name for name in names if norm(name) in items]


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({product, class, recurring, confidence, reason}, or with `group`,
    `pattern` or `stock_group` in place of product, for every such product not confirmed yet);
    nothing is confirmed. All or nothing: a bad proposal (E877) stores none.
    Returns how many were stored."""
    families = {row["product"]: family(row) for row in list_products(run, company, True)}
    with company_database(run, company) as con:
        proposals = _each_product(con, proposals, families)
    return mapping_table.propose(run, company, SPEC, proposals, check_class)


def confirm(
    run: Run,
    company: str,
    ids: list[int],
    chosen: str | None = None,
    *,
    recurring: bool | None = None,
    actor: str,
) -> list[dict[str, Any]]:
    """Confirm the products' proposed classes (or `chosen` instead) and whether they recur (or
    `recurring`), all or nothing. E877 for an unknown id, a class fin does not know, or a product
    with no proposal and no class, or no yes or no on recurring, given."""
    if recurring is None:
        with company_database(run, company) as con:
            unsaid = [r for r in mapping_table.rows(con, SPEC, ids) if r["recurring"] is None]
        if unsaid and chosen is not None:
            raise ProductClassInvalid(
                f"product #{unsaid[0]['product_class_id']} has no proposal: say with "
                "--recurring or --not-recurring whether it recurs"
            )
    return mapping_table.confirm(
        run, company, SPEC, ids, chosen, actor=actor, check=check_class,
        extra=None if recurring is None else lambda _: {"recurring": recurring},
    )  # fmt: skip


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the products' proposals, all or nothing (E877 for an unknown id). A rejected product
    is unmapped until a new proposal is confirmed."""
    return mapping_table.reject(run, company, SPEC, ids, actor=actor)


def sold_as(row: dict[str, Any]) -> str:
    """What the loaded sales lines say about the product: its order types, its service types and
    how many lines carry a Purchase Id ("" when they say nothing)."""
    said = [
        f"order type {', '.join(row['order_types'])}" if row.get("order_types") else "",
        f"service type {', '.join(row['service_types'])}" if row.get("service_types") else "",
        f"{row['purchase_ids']} with a Purchase Id" if row.get("purchase_ids") else "",
    ]
    return "; ".join(part for part in said if part)


def class_text(row: dict[str, Any]) -> str:
    """'resale, recurring' or 'hardware, not recurring' ("" without a class)."""
    if not row["class"]:
        return ""
    return f"{row['class']}, {'' if row['recurring'] else 'not '}recurring"


def format_product(row: dict[str, Any]) -> str:
    line = f"product #{row['product_class_id']} [{row['status']}] {row['product']!r}"
    line += f": {row.get('lines', 0)} sales lines"
    if detail := sold_as(row):
        line += f" ({detail})"
    if row["class"]:
        line += f" -> {class_text(row)}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

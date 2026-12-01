"""The Mappings screen's columns for each review kind (`fin.services.reviews.KINDS`): the item,
what fin knows about it and, last, what is proposed. `fin review list` prints the same rows as
one line each (`Kind.text`)."""

from collections.abc import Callable
from typing import Any, NamedTuple

Row = dict[str, Any]


class Column(NamedTuple):
    head: str
    read: Callable[[Row], str]
    num: bool = False


def _text(key: str) -> Callable[[Row], str]:
    return lambda row: "" if row.get(key) is None else str(row[key])


def _joined(key: str) -> Callable[[Row], str]:
    return lambda row: ", ".join(row.get(key) or [])


def _found_in(row: Row) -> str:
    places = (("trial balance", row["in_tb"]), ("vouchers", row["in_lv"]))
    return ", ".join(name for name, present in places if present)


def _sector(row: Row) -> str:
    return "not a customer" if row.get("non_customer") else row["sector"] or ""


def _types(row: Row) -> str:
    said = [
        f"order type {', '.join(row['order_types'])}" if row.get("order_types") else "",
        f"service type {', '.join(row['service_types'])}" if row.get("service_types") else "",
        f"{row['purchase_ids']} with a Purchase Id" if row.get("purchase_ids") else "",
    ]
    return "; ".join(part for part in said if part)


def _receipts(row: Row) -> str:
    return "; ".join(f"{b['currency']} {b['amount']} on {b['date']}" for b in row["bank"])


def _invoices(row: Row) -> str:
    return "; ".join(
        f"{i['invoice_no']} {i['customer']} {i['currency']} {i['amount_inr']} on {i['date']}"
        for i in row["invoices"]
    )


def _group_reason(row: Row) -> str:
    return f"{row['reason']}; source: {row['source']}"


COLUMNS: dict[str, tuple[Column, ...]] = {
    "ledgers": (
        Column("Ledger", _text("ledger")),
        Column("Group", _text("group_name")),
        Column("Found in", _found_in),
        Column("Proposed account", _text("account")),
    ),
    "customers": (
        Column("Customer", _text("customer")),
        Column("Sales lines", _text("lines"), True),
        Column("Products", _joined("products")),
        Column("Proposed sector", _sector),
    ),
    "products": (
        Column("Product", _text("product")),
        Column("Sales lines", _text("lines"), True),
        Column("Sold as", _types),
        Column("Proposed class", _text("class")),
    ),
    "stock": (
        Column("Stock group", _text("stock_group")),
        Column("Items", _text("items"), True),
        Column("Proposed class", _text("account")),
    ),
    "measures": (
        Column("Measure", _text("measure")),
        Column("Label", _text("label")),
        Column("Unit", _text("unit_of_measure")),
    ),
    "merges": (
        Column("Customer", _text("customer")),
        Column("Sales lines", _text("lines"), True),
        Column("Merge into", _text("into_customer")),
        Column("Its sales lines", _text("into_lines"), True),
    ),
    "groups": (
        Column("Customer", _text("customer")),
        Column("Grouped with", _joined("others")),
        Column("Proposed group", _text("group_token")),
    ),
    "tax": (
        Column("Ledger", _text("ledger")),
        Column("Group", _text("group_name")),
        Column("Proposed tax class", _text("tax_class")),
    ),
    "related": (
        Column("Party", _text("party")),
        Column("Link", _text("link_kind")),
        Column("Linked to", _text("target")),
    ),
    "netdebt": (
        Column("Ledger", _text("ledger")),
        Column("Account", _text("account")),
        Column("Default class", _text("default_class")),
        Column("Proposed class", _text("debt_class")),
    ),
    "matches": (
        Column("Receipts", _receipts),
        Column("Invoices", _invoices),
    ),
}

REASONS: dict[str, Callable[[Row], str]] = {
    "measures": _text("description"),
    "groups": _group_reason,
}


def heads(kind: str) -> list[tuple[str, str]]:
    """The kind's column heads, each with the cell class a number column takes."""
    return [(c.head, "num" if c.num else "") for c in COLUMNS[kind]]


def cells(kind: str, row: Row) -> list[tuple[str, str]]:
    """One waiting row under `heads`: each cell's text and its class."""
    return [(c.read(row), "num" if c.num else "") for c in COLUMNS[kind]]


def reason(kind: str, row: Row) -> str:
    return REASONS.get(kind, _text("reason"))(row)

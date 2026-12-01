"""The review kinds other than mapping items: Tally ledgers, customer sectors, revenue classes,
customer merges and groups, tax ledger classes, related party links, net debt classes and bank
match proposals, stock groups and measures (SPEC-23 row 7). Each is listed, confirmed and
rejected the same way from `fin review list|confirm|reject <co> --<kind>` and from the Mappings
screen; only the user decides (`actor`, `fin.actor`). `choice` is the value the user picks
instead of the proposal (an account, a sector, a class or a tax class) for the kinds that have
one."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fin.audit.errors import InvalidMapping
from fin.audit.logger import Run
from fin.diligence import (
    bank_proposals,
    customer_groups,
    customer_merges,
    customers,
    ledgers,
    netdebt,
    product_classes,
    stock_groups,
)
from fin.disclosures import related
from fin.fdd import tax_ledgers
from fin.figures import measures
from fin.services.result import ActionResult, perform

Rows = list[dict[str, Any]]


def _ledgers(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = ledgers.confirm(run, company, ids, choice, actor=actor)
    return [f"ledger #{r['ledger_id']} {r['ledger']!r} confirmed as {r['account']}" for r in rows]


def _customers(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = customers.confirm(run, company, ids, choice, actor=actor)
    return [
        f"customer #{r['customer_id']} {r['customer']} confirmed as {r['sector']}" for r in rows
    ]


def _products(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = product_classes.confirm(run, company, ids, choice, actor=actor)
    return [
        f"product #{r['product_class_id']} {r['product']!r} confirmed as {r['class']}" for r in rows
    ]


def _stock(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = stock_groups.confirm(run, company, ids, choice, actor=actor)
    return [
        f"stock group #{r['stock_group_id']} {r['stock_group']!r} confirmed as {r['account']}"
        for r in rows
    ]


def _measures(run: Run, ids: list[int], target: str, actor: str) -> list[str]:
    """Measures are shared by every company: the company of the review is not used."""
    return [
        f"measure #{i} {measures.decide_id(run, i, target, actor=actor)['measure']} {target}"
        for i in dict.fromkeys(ids)
    ]


def _tax(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = tax_ledgers.confirm(run, company, ids, choice, actor=actor)
    return [
        f"tax ledger #{r['tax_ledger_id']} {r['ledger']!r} confirmed as {r['tax_class']}"
        for r in rows
    ]


def _related(run: Run, company: str, ids: list[int], status: str, actor: str) -> list[str]:
    return [
        f"link #{r['link_id']} {r['party']} -> {r['link_kind']} {r['target']} {status}"
        for r in related.decide(run, company, ids, status, actor=actor)
    ]


def _matches(run: Run, company: str, ids: list[int], status: str) -> list[str]:
    done = bank_proposals.decide(run, company, ids, status)
    after = "; applied by the next bank_vs_invoices run" if status == "confirmed" else ""
    return [f"match #{i} {status}{after}" for i in done]


def _netdebt(run: Run, company: str, ids: list[int], status: str) -> list[str]:
    return [netdebt.format_class(r) for r in netdebt.decide(run, company, ids, status)]


def _merges(run: Run, company: str, ids: list[int], status: str, actor: str) -> list[str]:
    rows = customer_merges.decide(run, company, ids, status, actor=actor)
    return [
        f"merge #{r['merge_id']} {r['customer']} into {r['into_customer']} {status}" for r in rows
    ]


def _groups(run: Run, company: str, ids: list[int], status: str, actor: str) -> list[str]:
    rows = customer_groups.decide(run, company, ids, status, actor=actor)
    return [
        f"group link #{r['group_link_id']} {r['customer']} -> {r['group_token']} {status}"
        for r in rows
    ]


def _rejected(rows: Rows, key: str, name: str, what: str) -> list[str]:
    return [f"{what} #{r[key]} {r[name]!r} rejected" for r in rows]


@dataclass(frozen=True)
class Kind:
    title: str
    id_key: str
    waiting: Callable[[Run, str], Rows]
    text: Callable[[dict[str, Any]], str]
    confirm: Callable[[Run, str, list[int], str | None, str], list[str]]
    reject: Callable[[Run, str, list[int], str], list[str]]
    choice: str | None = None
    proposal: str | None = None

    def proposed(self, row: dict[str, Any]) -> bool:
        """Whether Confirm alone can take the row: a kind whose proposal can be missing (a
        customer with no proposed sector) needs the choice instead."""
        return self.proposal is None or row.get(self.proposal) is not None


KINDS: dict[str, Kind] = {
    "ledgers": Kind(
        "Tally ledgers",
        "ledger_id",
        lambda run, co: ledgers.list_ledgers(run, co, True),
        ledgers.format_ledger,
        _ledgers,
        lambda run, co, ids, actor: _rejected(
            ledgers.reject(run, co, ids, actor=actor), "ledger_id", "ledger", "ledger"
        ),
        "account",
    ),
    "customers": Kind(
        "Customer sectors",
        "customer_id",
        lambda run, co: customers.list_customers(run, co, True),
        customers.format_customer,
        _customers,
        lambda run, co, ids, actor: [
            f"customer #{r['customer_id']} {r['customer']} rejected"
            for r in customers.reject(run, co, ids, actor=actor)
        ],
        "sector",
        "sector",
    ),
    "products": Kind(
        "Revenue classes",
        "product_class_id",
        lambda run, co: product_classes.list_products(run, co, True),
        product_classes.format_product,
        _products,
        lambda run, co, ids, actor: _rejected(
            product_classes.reject(run, co, ids, actor=actor),
            "product_class_id",
            "product",
            "product",
        ),
        "class",
        "class",
    ),
    "stock": Kind(
        "Stock groups to inventory classes",
        "stock_group_id",
        lambda run, co: stock_groups.list_groups(run, co, True),
        stock_groups.format_group,
        _stock,
        lambda run, co, ids, actor: _rejected(
            stock_groups.reject(run, co, ids, actor=actor),
            "stock_group_id",
            "stock_group",
            "stock group",
        ),
        "class",
        "account",
    ),
    "measures": Kind(
        "Measures",
        "measure_id",
        lambda run, _co: measures.list_measures(run.root, "proposed"),
        measures.format_measure,
        lambda run, _co, ids, _choice, actor: _measures(run, ids, "confirmed", actor),
        lambda run, _co, ids, actor: _measures(run, ids, "rejected", actor),
    ),
    "merges": Kind(
        "Customer merges",
        "merge_id",
        lambda run, co: customer_merges.list_merges(run, co, True),
        customer_merges.format_merge,
        lambda run, co, ids, _choice, actor: _merges(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _merges(run, co, ids, "rejected", actor),
    ),
    "groups": Kind(
        "Customer groups",
        "group_link_id",
        lambda run, co: customer_groups.list_groups(run, co, True),
        customer_groups.format_group,
        lambda run, co, ids, _choice, actor: _groups(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _groups(run, co, ids, "rejected", actor),
    ),
    "tax": Kind(
        "Tax ledger classes",
        "tax_ledger_id",
        lambda run, co: tax_ledgers.list_rows(run, co, True),
        tax_ledgers.format_row,
        _tax,
        lambda run, co, ids, actor: _rejected(
            tax_ledgers.reject(run, co, ids, actor=actor), "tax_ledger_id", "ledger", "tax ledger"
        ),
        "tax class",
    ),
    "related": Kind(
        "Related party links",
        "link_id",
        lambda run, co: related.list_links(run, co, True),
        related.format_link,
        lambda run, co, ids, _choice, actor: _related(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _related(run, co, ids, "rejected", actor),
    ),
    "netdebt": Kind(
        "Net debt classes",
        "class_id",
        lambda run, co: netdebt.list_classes(run, co, True),
        netdebt.format_class,
        lambda run, co, ids, _choice, _actor: _netdebt(run, co, ids, "confirmed"),
        lambda run, co, ids, _actor: _netdebt(run, co, ids, "rejected"),
    ),
    "matches": Kind(
        "Bank matches",
        "proposal_id",
        lambda run, co: bank_proposals.list_proposals(run, co, True),
        bank_proposals.format_proposal,
        lambda run, co, ids, _choice, _actor: _matches(run, co, ids, "confirmed"),
        lambda run, co, ids, _actor: _matches(run, co, ids, "rejected"),
    ),
}


def confirm_items(
    root: Path,
    company: str,
    ids: list[int],
    *,
    kind: str,
    via: str,
    actor: str,
    choice: str | None = None,
) -> ActionResult:
    """`fin review confirm <co> <ids> --<kind>`: the proposals (or `choice` instead)."""
    spec = KINDS[kind]

    def body(run: Run) -> list[str]:
        if choice is not None and spec.choice is None:
            raise InvalidMapping(f"a {kind} item has nothing to choose; confirm or reject it")
        return spec.confirm(run, company, ids, choice, actor)

    args = {"company": company, "ids": ids, kind: True, "choice": choice}
    return perform(root, "review confirm", args | {"via": via, "actor": actor}, body)


def mark_non_customers(
    root: Path, company: str, ids: list[int], *, via: str, actor: str
) -> ActionResult:
    """`fin review confirm <co> <ids> --customers --non-customer`: the user marks register
    "customers" as not customers (a rebate or an incentive booked as a sale)."""

    def body(run: Run) -> list[str]:
        return [
            f"customer #{r['customer_id']} {r['customer']} marked not a customer"
            for r in customers.mark_non_customers(run, company, ids, actor=actor)
        ]

    args = {"company": company, "ids": ids, "customers": True, "non_customer": True}
    return perform(root, "review confirm", args | {"via": via, "actor": actor}, body)


def reject_items(
    root: Path, company: str, ids: list[int], *, kind: str, via: str, actor: str
) -> ActionResult:
    """`fin review reject <co> <ids> --<kind>`."""
    args = {"company": company, "ids": ids, kind: True, "via": via, "actor": actor}
    return perform(
        root, "review reject", args, lambda run: KINDS[kind].reject(run, company, ids, actor)
    )

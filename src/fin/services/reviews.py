"""The review kinds other than mapping items: Tally ledgers, customer sectors, revenue classes,
customer merges and groups, tax ledger classes, related party links, net debt classes and bank match
proposals, stock groups and measures (SPEC-23 row 7). Each is listed, confirmed and rejected the
same way from `fin review list|confirm|reject <co> --<kind>` and from the deal page's Mappings tab;
only the user decides (`actor`, `fin.actor`). `choice` is the value the user picks instead of the
proposal (an account, a sector, a class or a tax class) for the kinds that have one. A waiting row
is shown two ways: as one line (`Kind.text`, what `fin review list` prints) and under column heads
(`Kind.columns`, the Mappings tab). A fact that is more than a key of the row is read by one
function of the kind's module, which both call."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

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
from fin.ids import Ids, chosen, left_out, logged, spelled
from fin.output.listed import counted
from fin.services.result import ActionResult, perform

Row = dict[str, Any]
Rows = list[Row]


class Column(NamedTuple):
    """A column of a review kind: its head, a waiting row's text under it, and whether it is a
    number."""

    head: str
    read: Callable[[Row], str]
    num: bool = False


def _text(key: str) -> Callable[[Row], str]:
    return lambda row: "" if row[key] is None else str(row[key])


_REASON = _text("reason")
_SALES_LINES = Column("Sales lines", _text("lines"), True)
_PROPOSED_CLASS = "Proposed class"


def _ledgers(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = ledgers.confirm(run, company, ids, choice, actor=actor)
    return [f"ledger #{r['ledger_id']} {r['ledger']!r} confirmed as {r['account']}" for r in rows]


def _customers(run: Run, company: str, ids: list[int], choice: str | None, actor: str) -> list[str]:
    rows = customers.confirm(run, company, ids, choice, actor=actor)
    return [
        f"customer #{r['customer_id']} {r['customer']} confirmed as {r['sector']}" for r in rows
    ]


def _products(
    run: Run,
    company: str,
    ids: list[int],
    choice: str | None,
    actor: str,
    recurring: bool | None = None,
) -> list[str]:
    rows = product_classes.confirm(run, company, ids, choice, recurring=recurring, actor=actor)
    return [
        f"product #{r['product_class_id']} {r['product']!r} confirmed as "
        f"{product_classes.class_text(r)}"
        for r in rows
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
    text: Callable[[Row], str]
    columns: tuple[Column, ...]
    confirm: Callable[[Run, str, list[int], str | None, str], list[str]]
    reject: Callable[[Run, str, list[int], str], list[str]]
    choice: str | None = None
    proposal: str | None = None
    reason: Callable[[Row], str] = _REASON

    def proposed(self, row: Row) -> bool:
        """Whether Confirm alone can take the row: a kind whose proposal can be missing (a
        customer with no proposed sector) needs the choice instead."""
        return self.proposal is None or row.get(self.proposal) is not None


KINDS: dict[str, Kind] = {
    "ledgers": Kind(
        "Tally ledgers",
        "ledger_id",
        lambda run, co: ledgers.list_ledgers(run, co, True),
        ledgers.format_ledger,
        (
            Column("Ledger", _text("ledger")),
            Column("Group", _text("group_name")),
            Column("Latest balance (Rs)", ledgers.balance_text, True),
            Column("Proposed account", _text("account")),
        ),
        _ledgers,
        lambda run, co, ids, actor: _rejected(
            ledgers.reject(run, co, ids, actor=actor), "ledger_id", "ledger", "ledger"
        ),
        "account",
        "account",
    ),
    "customers": Kind(
        "Customer sectors",
        "customer_id",
        lambda run, co: customers.list_customers(run, co, True),
        customers.format_customer,
        (
            Column("Customer", _text("customer")),
            _SALES_LINES,
            Column("Products", customers.products),
            Column("Proposed sector", customers.proposed_sector),
        ),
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
        (
            Column("Product", _text("product")),
            _SALES_LINES,
            Column("Sold as", product_classes.sold_as),
            Column(_PROPOSED_CLASS, product_classes.class_text),
        ),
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
        (
            Column("Stock group", _text("stock_group")),
            Column("Items", _text("items"), True),
            Column(_PROPOSED_CLASS, _text("account")),
        ),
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
        (
            Column("Measure", _text("measure")),
            Column("Label", _text("label")),
            Column("Unit", _text("unit_of_measure")),
        ),
        lambda run, _co, ids, _choice, actor: _measures(run, ids, "confirmed", actor),
        lambda run, _co, ids, actor: _measures(run, ids, "rejected", actor),
        reason=_text("description"),
    ),
    "merges": Kind(
        "Customer merges",
        "merge_id",
        lambda run, co: customer_merges.list_merges(run, co, True),
        customer_merges.format_merge,
        (
            Column("Customer", _text("customer")),
            _SALES_LINES,
            Column("Merge into", _text("into_customer")),
            Column("Its sales lines", _text("into_lines"), True),
        ),
        lambda run, co, ids, _choice, actor: _merges(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _merges(run, co, ids, "rejected", actor),
    ),
    "groups": Kind(
        "Customer groups",
        "group_link_id",
        lambda run, co: customer_groups.list_groups(run, co, True),
        customer_groups.format_group,
        (
            Column("Customer", _text("customer")),
            Column("Grouped with", customer_groups.grouped_with),
            Column("Proposed group", _text("group_token")),
        ),
        lambda run, co, ids, _choice, actor: _groups(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _groups(run, co, ids, "rejected", actor),
        reason=customer_groups.reason_and_source,
    ),
    "tax": Kind(
        "Tax ledger classes",
        "tax_ledger_id",
        lambda run, co: tax_ledgers.list_rows(run, co, True),
        tax_ledgers.format_row,
        (
            Column("Ledger", _text("ledger")),
            Column("Group", _text("group_name")),
            Column("Proposed tax class", _text("tax_class")),
        ),
        _tax,
        lambda run, co, ids, actor: _rejected(
            tax_ledgers.reject(run, co, ids, actor=actor), "tax_ledger_id", "ledger", "tax ledger"
        ),
        "tax class",
        "tax_class",
    ),
    "related": Kind(
        "Related party links",
        "link_id",
        lambda run, co: related.list_links(run, co, True),
        related.format_link,
        (
            Column("Party", _text("party")),
            Column("Link", _text("link_kind")),
            Column("Linked to", _text("target")),
        ),
        lambda run, co, ids, _choice, actor: _related(run, co, ids, "confirmed", actor),
        lambda run, co, ids, actor: _related(run, co, ids, "rejected", actor),
    ),
    "netdebt": Kind(
        "Net debt classes",
        "class_id",
        lambda run, co: netdebt.list_classes(run, co, True),
        netdebt.format_class,
        (
            Column("Ledger", _text("ledger")),
            Column("Account", _text("account")),
            Column("Default class", _text("default_class")),
            Column(_PROPOSED_CLASS, _text("debt_class")),
        ),
        lambda run, co, ids, _choice, _actor: _netdebt(run, co, ids, "confirmed"),
        lambda run, co, ids, _actor: _netdebt(run, co, ids, "rejected"),
        proposal="debt_class",
    ),
    "matches": Kind(
        "Bank matches",
        "proposal_id",
        lambda run, co: bank_proposals.list_proposals(run, co, True),
        bank_proposals.format_proposal,
        (
            Column("Receipts", bank_proposals.receipts),
            Column("Invoices", bank_proposals.invoices),
        ),
        lambda run, co, ids, _choice, _actor: _matches(run, co, ids, "confirmed"),
        lambda run, co, ids, _actor: _matches(run, co, ids, "rejected"),
    ),
}


def _decided(lines: list[str], ids: list[int], kind: str, status: str) -> list[str]:
    return counted(lines, f"{KINDS[kind].title}: {len(ids)} {status} ({spelled(ids)})")


def _waiting(run: Run, company: str, spec: Kind, any_value: bool) -> tuple[list[int], list[int]]:
    """The ids of the waiting rows that can be decided as they are, and of those with no proposal
    (none when a value was given for them)."""
    ready: list[int] = []
    bare: list[int] = []
    for row in spec.waiting(run, company):
        (ready if any_value or spec.proposed(row) else bare).append(row[spec.id_key])
    return ready, bare


def confirm_items(
    root: Path,
    company: str,
    ids: Ids,
    *,
    kind: str,
    via: str,
    actor: str,
    choice: str | None = None,
    recurring: bool | None = None,
) -> ActionResult:
    """`fin review confirm <co> <ids> --<kind>`: the proposals (or `choice` instead, and for
    products `recurring`). A range takes the waiting rows in it that have a proposal."""
    spec = KINDS[kind]

    def body(run: Run) -> list[str]:
        if choice is not None and spec.choice is None:
            raise InvalidMapping(f"a {kind} item has nothing to choose; confirm or reject it")
        ready, bare = _waiting(run, company, spec, choice is not None)
        picked = chosen(ids, ready, InvalidMapping)
        lines = (
            spec.confirm(run, company, picked, choice, actor)
            if recurring is None
            else _products(run, company, picked, choice, actor, recurring)
        )
        return _decided(lines, picked, kind, "confirmed") + left_out(ids, bare)

    args = {
        "company": company,
        "ids": logged(ids),
        kind: True,
        "choice": choice,
        "recurring": recurring,
    }
    return perform(root, "review confirm", args | {"via": via, "actor": actor}, body)


def mark_non_customers(root: Path, company: str, ids: Ids, *, via: str, actor: str) -> ActionResult:
    """`fin review confirm <co> <ids> --customers --non-customer`: the user marks register
    "customers" as not customers (a rebate or an incentive booked as a sale)."""

    def body(run: Run) -> list[str]:
        ready, _ = _waiting(run, company, KINDS["customers"], True)
        picked = chosen(ids, ready, InvalidMapping)
        lines = [
            f"customer #{r['customer_id']} {r['customer']} marked not a customer"
            for r in customers.mark_non_customers(run, company, picked, actor=actor)
        ]
        return _decided(lines, picked, "customers", "marked not customers")

    args = {"company": company, "ids": logged(ids), "customers": True, "non_customer": True}
    return perform(root, "review confirm", args | {"via": via, "actor": actor}, body)


def reject_items(
    root: Path, company: str, ids: Ids, *, kind: str, via: str, actor: str
) -> ActionResult:
    """`fin review reject <co> <ids> --<kind>`."""
    spec = KINDS[kind]

    def body(run: Run) -> list[str]:
        picked = chosen(ids, _waiting(run, company, spec, True)[0], InvalidMapping)
        return _decided(spec.reject(run, company, picked, actor), picked, kind, "rejected")

    args = {"company": company, "ids": logged(ids), kind: True, "via": via, "actor": actor}
    return perform(root, "review reject", args, body)

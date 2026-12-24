"""`fin review list|confirm|reject`: mapping items (`fin.map.review`) and the other review kinds
(`fin.services.reviews`). Confirm and reject call the same services as the deal page."""

from collections.abc import Callable
from typing import Annotated, Any

import typer

from fin.actor import from_environment
from fin.audit.errors import DependencyMissing, EngagementState
from fin.audit.logger import Run, execute
from fin.db.conn import no_company_message
from fin.diligence import (
    bank_proposals,
    customer_groups,
    customer_merges,
    customers,
    ledgers,
    product_classes,
    stock_groups,
)
from fin.diligence.customers import list_customers
from fin.diligence.ledgers import list_ledgers
from fin.disclosures import related
from fin.fdd import tax_ledgers
from fin.figures import measures
from fin.map import candidates, review, review_netdebt
from fin.map.commands import (
    CompanyArg,
    CustomersOption,
    GroupsOption,
    LedgersOption,
    MatchesOption,
    MeasuresOption,
    MergesOption,
    NetdebtOption,
    NonCustomerOption,
    OptionalCompany,
    ProductClassOption,
    ProductsOption,
    RecurringOption,
    RelatedOption,
    StockOption,
    TaxClassOption,
    TaxOption,
)
from fin.output.as_json import json_option
from fin.output.listed import FullOption, echo_rows, slim
from fin.paths import companies_dir, company_db_path, data_dir
from fin.services import decisions, reviews
from fin.services.result import show

review_app = typer.Typer(
    no_args_is_help=True, help="Review mapping proposals: list, confirm or reject them."
)
KIND_ORDER = (
    "netdebt",
    "related",
    "tax",
    "matches",
    "customers",
    "products",
    "stock",
    "measures",
    "merges",
    "groups",
    "ledgers",
)


RUN_COLUMNS = ("run_id", "changed_at")
"""The columns of a mapping row left out of its JSON: `fin audit` has them."""


def _placement(adds: bool, parent: str) -> str:
    """How an account rolls into its parent: "+ parent" (adds) or "- parent" (subtracts)."""
    sign = "+" if adds else "-"
    return f"{sign} {parent}"


def _line(item: review.Item) -> str:
    line = f"{item['company']} #{item['id']} [{item['status']}] {item['statement']} / "
    line += f"{item['section']!r} {item['label']!r} ({item['facts']} facts)"
    if item["account"]:
        line += f" -> {item['account']} (confidence {item['confidence']}): {item['reason']}"
    new = item.get("new_account")
    if new:
        into = _placement(new["sign"] == 1, new["parent"]) if new["parent"] else "top line"
        line += f"\n  NEW ACCOUNT {item['account']}: {into}, {new['unit']}, {new['description']!r}"
    return line


def _items(run: Run, company: str | None, include_rejected: bool = False) -> list[review.Item]:
    """The items of one company (or of every company with a pending file), tagged with it."""
    found = []
    for name in [company] if company else review.companies_with_pending(run.root):
        pending = review.read_pending(run.root, name)
        chosen = pending["items"] if include_rejected else review.open_items(pending)
        found.extend({"company": name, **item} for item in chosen)
    return found


def _list_matches(run: Run, company: str, all_items: bool, json_output: bool, full: bool) -> None:
    rows = bank_proposals.list_proposals(run, company, not all_items)
    echo_rows(rows, json_output, bank_proposals.format_proposal, "nothing waiting", full)


def _rows_by_company(
    run: Run, company: str | None, all_items: bool, lister: Callable[[Run, str, bool], list[Any]]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in [company] if company else _ledger_companies(run):
        rows += [{"company": name, **row} for row in lister(run, name, not all_items)]
    return rows


def _list_review_items(
    run: Run, company: str | None, all_items: bool, json_output: bool, full: bool
) -> None:
    if company and not company_db_path(run.root, company).is_file():
        raise DependencyMissing(no_company_message(company))
    items = _items(run, company, all_items)
    run.pending_review = len(items)
    waiting = [] if json_output or not company else _waiting(run, company)
    if items or not waiting:
        shown = _for_proposing(run, items, company) if json_output else items
        echo_rows(shown, json_output, _line, "nothing to review", full)
    for line in waiting:
        typer.echo(line)


def _for_proposing(run: Run, items: list[review.Item], company: str | None) -> list[dict[str, Any]]:
    """The items without what a proposal does not need (nor the company, when only one is asked
    for); one with no account yet has `candidates`, the accounts it may belong to, most likely
    first."""
    likely = candidates.for_review(run.root) if items else None
    rows = []
    for item in items:
        row = dict(item)
        if likely and row["account"] is None:
            row["status"] = None if row["status"] == "pending" else row["status"]
            row["candidates"] = likely.of(row["statement"], row["section"], row["label"])
        rows.append(row)
    return slim(rows, "facts", "where", *(["company"] if company else []))


def _waiting(run: Run, company: str) -> list[str]:
    """What waits in the other review kinds, a line per kind with the command that lists it. A kind
    that needs an engagement has nothing waiting without one."""
    out = []
    for kind, spec in reviews.KINDS.items():
        try:
            count = len(spec.waiting(run, company))
        except EngagementState:
            continue
        if count:
            out.append(f"{spec.title}: {count} (`fin review list {company} --{kind}`)")
    return out


def _need_company(company: str | None, flag: str) -> str:
    if company is None:
        raise typer.BadParameter(f"{flag} needs a company")
    return company


def _list_related(
    run: Run, company: str | None, all_items: bool, json_output: bool, full: bool
) -> None:
    rows = related.list_links(run, _need_company(company, "--related"), not all_items)
    echo_rows(rows, json_output, related.format_link, "no related party links waiting", full)


@review_app.command("list")
def review_list(  # NOSONAR  # noqa: PLR0913
    company: OptionalCompany = None,
    json_output: Annotated[bool, json_option("Print items as JSON.")] = False,
    all_items: Annotated[bool, typer.Option("--all", help="Include rejected items.")] = False,
    full: FullOption = False,
    ledger_items: LedgersOption = False,
    match_items: MatchesOption = False,
    customer_items: CustomersOption = False,
    product_items: ProductsOption = False,
    merge_items: MergesOption = False,
    group_items: GroupsOption = False,
    tax_items: TaxOption = False,
    related_items: RelatedOption = False,
    netdebt_items: NetdebtOption = False,
    stock_items: StockOption = False,
    measure_items: MeasuresOption = False,
) -> None:
    """List the items waiting for review (from review/<company>/pending.json), or with --ledgers
    the Tally ledgers waiting for an account (--all: every ledger), or with --customers the
    customers waiting for a sector, or with --products the products waiting for a revenue class,
    or with --merges the duplicate customer merges, or with --groups the customer group links,
    or with --matches the bank match proposals waiting for the
    user, or with --tax the tax ledger classes waiting (--all: every one), or with --related the
    related party links Claude proposed (--all: every link), or with --netdebt the net debt
    class proposals, or with --stock the stock groups waiting for an inventory class, or with
    --measures the proposed measures."""

    def body(run: Run) -> None:
        if stock_items or measure_items:
            _list_kind(
                run, company, "stock" if stock_items else "measures", all_items, json_output, full
            )
            return
        kinds = (
            ledger_items,
            match_items,
            customer_items,
            product_items,
            merge_items,
            group_items,
            tax_items,
            related_items,
        )
        if netdebt_items:
            names = [company] if company else _ledger_companies(run)
            review_netdebt.list_classes(run, names, all_items, json_output, any(kinds))
        elif related_items:
            _list_related(run, company, all_items, json_output, full)
        elif match_items:
            _list_matches(run, _need_company(company, "--matches"), all_items, json_output, full)
        elif customer_items:
            _echo_customers(
                _rows_by_company(run, company, all_items, list_customers), json_output, full
            )
        elif product_items:
            rows = _rows_by_company(run, company, all_items, product_classes.list_products)
            _echo_products(rows, json_output, full)
        elif merge_items or group_items:
            _echo_links(run, company, all_items, json_output, full, merge_items)
        elif tax_items:
            _echo_tax(
                _rows_by_company(run, company, all_items, tax_ledgers.list_rows), json_output, full
            )
        elif ledger_items:
            _echo_ledgers(
                _rows_by_company(run, company, all_items, list_ledgers), json_output, full
            )
        else:
            _list_review_items(run, company, all_items, json_output, full)

    args = {
        "company": company,
        "json": json_output,
        "ledgers": ledger_items,
        "matches": match_items,
        "customers": customer_items,
        "products": product_items,
        "merges": merge_items,
        "groups": group_items,
        "tax": tax_items,
        "related": related_items,
        "netdebt": netdebt_items,
        "stock": stock_items,
        "measures": measure_items,
    }
    execute("review list", args, body)


def _list_kind(
    run: Run, company: str | None, kind: str, all_items: bool, json_output: bool, full: bool
) -> None:
    """--stock or --measures; --all adds the decided ones."""
    spec = reviews.KINDS[kind]
    if kind == "measures":
        rows = measures.list_measures(run.root, None if all_items else "proposed")
    else:
        rows = stock_groups.list_groups(run, _need_company(company, "--stock"), not all_items)
    echo_rows(rows, json_output, spec.text, f"no {spec.title.lower()} waiting", full)


def _check_unused(
    tax_class: str | None = None,
    sector: str | None = None,
    product_class: str | None = None,
    non_customer: bool = False,
) -> None:
    """Usage errors for options that belong to another kind of item."""
    if tax_class is not None:
        raise typer.BadParameter("--tax-class applies to --tax")
    if sector is not None:
        raise typer.BadParameter("--sector applies to --customers")
    if product_class is not None:
        raise typer.BadParameter("--class applies to --products or --stock")
    if non_customer:
        raise typer.BadParameter("--non-customer applies to --customers")


def _kind(flags: dict[str, bool]) -> str | None:
    """The review kind the flags name (the first in KIND_ORDER), or None for mapping items."""
    return next((kind for kind in KIND_ORDER if flags[kind]), None)


CHOICE_OPTION = {
    "ledgers": "account",
    "customers": "sector",
    "products": "class",
    "stock": "class",
    "tax": "tax_class",
}


def _confirm_choice(kind: str, flags: dict[str, bool], options: dict[str, Any]) -> str | None:
    """The value chosen instead of the proposal for `kind`. Refuses another review kind's flag and
    any option `kind` does not take (rule 15: no option is accepted and ignored)."""
    others = [f"--{k}" for k, on in flags.items() if on and k != kind]
    if others:
        raise typer.BadParameter(f"--{kind} does not combine with {', '.join(others)}")
    allowed = CHOICE_OPTION.get(kind)
    named = ("account", "sector", "class", "tax_class", "name", "parent", "each")
    unused = [k for k in named if options[k] and k != allowed]
    if options["scope"] != "company":
        unused.append("scope")
    if unused:
        listed = ", ".join("--" + k.replace("_", "-") for k in unused)
        raise typer.BadParameter(f"{listed}: not an option of --{kind}")
    return options[allowed] if allowed else None


@review_app.command("confirm")
def review_confirm(  # NOSONAR  # noqa: PLR0913
    company: CompanyArg,
    ids: Annotated[list[int], typer.Argument(help="Item ids from `fin review list`.")],
    account: Annotated[
        str | None, typer.Option(help="Account to use instead of the proposed one.")
    ] = None,
    scope: Annotated[
        str, typer.Option(help="global: every company; company: this company only.")
    ] = "company",
    name: Annotated[
        str | None, typer.Option(help="New-account proposal: add it under this name instead.")
    ] = None,
    parent: Annotated[
        str | None, typer.Option(help="New-account proposal: add it under this parent instead.")
    ] = None,
    each: Annotated[
        bool,
        typer.Option(
            "--each",
            help="Confirm every id on its own, low-confidence ones too (each one was looked at).",
        ),
    ] = False,
    ledger_items: LedgersOption = False,
    match_items: MatchesOption = False,
    customer_items: CustomersOption = False,
    sector: Annotated[
        str | None, typer.Option(help="--customers: the sector to use instead of the proposed one.")
    ] = None,
    non_customer: NonCustomerOption = False,
    product_items: ProductsOption = False,
    product_class: ProductClassOption = None,
    recurring: RecurringOption = None,
    merge_items: MergesOption = False,
    group_items: GroupsOption = False,
    tax_items: TaxOption = False,
    tax_class: TaxClassOption = None,
    related_items: RelatedOption = False,
    netdebt_items: NetdebtOption = False,
    stock_items: StockOption = False,
    measure_items: MeasuresOption = False,
) -> None:
    """Confirm items, all or nothing: the label joins the dictionary and the company's matching
    facts are confirmed. A proposal with confidence below 0.8 is confirmed only when its id is
    named alone or with --each; named with others it is left out and listed.
    The item must have a proposed account, or pass --account. A proposed new
    account is added to the dictionary first (--name and --parent change it; --account uses an
    existing account instead). Held documents and the documents whose facts changed are then
    checked again (a fix that clears a held document's findings loads it; a loaded document that
    now fails a check is held). With --ledgers the ids are ledger ids: their proposed accounts
    (or --account) are confirmed; only the user does this. With --customers the ids are customer
    ids: their proposed sectors (or --sector) are confirmed, or with --non-customer they are marked
    not customers (left out of retention, cohorts and concentration); only the user does this.
    With --products the ids are product ids: their proposed revenue classes (or --class) and
    whether they recur (or --recurring, --not-recurring) are confirmed; only the user does this.
    With --merges the ids are merge ids: the customers are
    merged in every customer view; with --groups, group link ids; only the user does either.
    With --tax the ids are tax ledger ids: their proposed
    classes (or --tax-class) are confirmed. With --related the ids are related party link ids;
    only the user does this. With --netdebt, net debt class ids; only the user confirms them.
    With --stock, stock group ids: their proposed inventory classes (or --class); with
    --measures, measure ids; only the user does either."""
    flags = {
        "stock": stock_items,
        "measures": measure_items,
        "netdebt": netdebt_items,
        "related": related_items,
        "tax": tax_items,
        "matches": match_items,
        "customers": customer_items,
        "products": product_items,
        "merges": merge_items,
        "groups": group_items,
        "ledgers": ledger_items,
    }
    options = {"account": account, "scope": scope, "name": name, "parent": parent, "each": each}
    kind = _kind(flags)
    if recurring is not None and kind != "products":
        raise typer.BadParameter("--recurring and --not-recurring apply to --products")
    if kind is None:
        _check_unused(tax_class, sector, product_class, non_customer)
        show(
            decisions.confirm_mappings(
                data_dir(), company, ids, via="cli", actor=from_environment(), **options
            )
        )
        return
    picked = {"sector": sector, "class": product_class, "tax_class": tax_class}
    choice = _confirm_choice(kind, flags, options | picked)
    if non_customer:
        if kind != "customers" or choice is not None:
            raise typer.BadParameter("--non-customer goes with --customers alone")
        show(
            reviews.mark_non_customers(
                data_dir(), company, ids, via="cli", actor=from_environment()
            )
        )
        return
    show(
        reviews.confirm_items(
            data_dir(),
            company,
            ids,
            kind=kind,
            via="cli",
            actor=from_environment(),
            choice=choice,
            recurring=recurring,
        )
    )


@review_app.command("reject")
def review_reject(
    company: CompanyArg,
    ids: Annotated[list[int], typer.Argument(help="Item ids from `fin review list`.")],
    ledger_items: LedgersOption = False,
    match_items: MatchesOption = False,
    customer_items: CustomersOption = False,
    product_items: ProductsOption = False,
    merge_items: MergesOption = False,
    group_items: GroupsOption = False,
    tax_items: TaxOption = False,
    related_items: RelatedOption = False,
    netdebt_items: NetdebtOption = False,
    stock_items: StockOption = False,
    measure_items: MeasuresOption = False,
) -> None:
    """Reject items, all or nothing: their facts stay unconfirmed. With --ledgers the ids are
    ledger ids: the ledgers stay unmapped. With --customers the ids are customer ids: the
    customers stay unmapped. With --products, product ids: the products stay unclassed. With
    --merges, merge ids: the customers stay apart (a confirmed merge is undone). With --groups,
    group link ids. With
    --matches they are match proposal ids. With --tax they are tax ledger ids: the ledgers have no
    tax class. With --related, related party link ids. With --netdebt, net debt class ids: the
    ledger keeps its default class. With --stock, stock group ids; with --measures, measure ids."""
    flags = {
        "stock": stock_items,
        "measures": measure_items,
        "netdebt": netdebt_items,
        "related": related_items,
        "tax": tax_items,
        "matches": match_items,
        "customers": customer_items,
        "products": product_items,
        "merges": merge_items,
        "groups": group_items,
        "ledgers": ledger_items,
    }
    actor = from_environment()
    kind = _kind(flags)
    if kind is None:
        show(decisions.reject_mappings(data_dir(), company, ids, via="cli", actor=actor))
        return
    others = {k for k, on in flags.items() if on and k != kind}
    if kind == "netdebt" and others:
        raise typer.BadParameter("--netdebt takes no other review option")
    alone = ("tax", "products", "stock", "measures", "merges", "groups")
    if others and (kind in alone or others & set(alone)):
        raise typer.BadParameter(
            "--tax, --products, --stock, --measures, --merges and --groups take no other review "
            "option"
        )
    show(reviews.reject_items(data_dir(), company, ids, kind=kind, via="cli", actor=actor))


def _echo_customers(rows: list[dict[str, Any]], json_output: bool, full: bool) -> None:
    rows = slim(rows, *RUN_COLUMNS) if json_output else rows
    echo_rows(rows, json_output, customers.format_customer, "no customers waiting", full)


def _echo_products(rows: list[dict[str, Any]], json_output: bool, full: bool) -> None:
    rows = slim(rows, *RUN_COLUMNS) if json_output else rows
    echo_rows(rows, json_output, product_classes.format_product, "no products waiting", full)


def _echo_links(
    run: Run, company: str | None, all_items: bool, json_output: bool, full: bool, merges: bool
) -> None:
    lister = customer_merges.list_merges if merges else customer_groups.list_groups
    text = customer_merges.format_merge if merges else customer_groups.format_group
    empty = f"no customer {'merges' if merges else 'groups'} waiting"
    rows = _rows_by_company(run, company, all_items, lister)
    echo_rows(rows, json_output, text, empty, full)


def _echo_tax(rows: list[dict[str, Any]], json_output: bool, full: bool) -> None:
    echo_rows(rows, json_output, tax_ledgers.format_row, "no tax ledgers waiting", full)


def _ledger_companies(run: Run) -> list[str]:
    return sorted(db.stem for db in companies_dir(run.root).glob("*.duckdb"))


def _echo_ledgers(rows: list[dict[str, Any]], json_output: bool, full: bool) -> None:
    rows = slim(rows, *RUN_COLUMNS) if json_output else rows
    echo_rows(rows, json_output, ledgers.format_ledger, "no ledgers waiting", full)

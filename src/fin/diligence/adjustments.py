"""Adjustments (`fin adjust ...`): proposed effects on EBITDA, revenue and costs, kept beside the
reported figures.

Reported facts are never changed. An adjustment has a period of the engagement, a scope, a category
(the playbook rule `adjustment_categories`), optionally the dictionary account it relates to,
signed effects in rupees (revenue effect, cost effect, and the EBITDA effect, which is always
revenue effect minus cost effect), a description, and evidence: a query, a finding or a source
reference (at least one), and the view it belongs to (SPEC-22 item 12, owner decision 14):
`investor`, `seller` or `both`; the bridge gives one adjusted EBITDA per view (`both` and
`investor`; `both` and `seller`). A reclassification between two cost accounts names both
(`account`, `from_account`) and the amount moved; its effects are 0. Claude proposes; the user
accepts or rejects (table `adjustments`, db/schema/diligence.sql):

    proposed -> accepted, or proposed -> rejected (with the reason);
    accepted -> rejected, when the user withdraws it (`fin adjust withdraw`, with the reason).

Accepting, rejecting or withdrawing needs gate G2 approved (fin.diligence.gates): E801 otherwise.
Accepting needs live evidence: a withdrawn query or a resolved or superseded finding is not evidence
(E805), and a recast whose cost is known (`_require_recast_cost`).

Every adjustment proposed or decided is appended to the audit table `diligence_events`.
"""

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin.audit.errors import AdjustmentInvalid, DiligenceChangeRefused
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence import gates
from fin.diligence.engagement import company_database, record_event, require_open, rupees
from fin.diligence.evidence import checked
from fin.diligence.open_items import NO_LIVE_EVIDENCE
from fin.map.dictionary import load_accounts
from fin.playbook import values
from fin.reconcile.recast import COST_NOT_KNOWN
from fin.wording import listed


def _get(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], company: str, adj_id: int
) -> dict[str, Any]:
    rows = fetch_dicts(
        con,
        "SELECT * FROM adjustments WHERE adj_id = ? AND engagement_id = ?",
        [adj_id, engagement["engagement_id"]],
    )
    if not rows:
        raise DiligenceChangeRefused(
            listed(
                f"adjustment {adj_id} is not an adjustment of {company}'s open engagement "
                f"#{engagement['engagement_id']}; nothing changed",
                company,
                "adjustments",
            )
        )
    return rows[0]


def _check_links(
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    company: str,
    query_id: int | None,
    finding_id: int | None,
) -> None:
    """E805 when the query is not one of the engagement's, or the finding does not exist."""
    if query_id is not None:
        found = con.execute(
            "SELECT count(*) FROM accountant_queries WHERE query_id = ? AND engagement_id = ?",
            [query_id, engagement["engagement_id"]],
        ).fetchone()
        if found is None or found[0] == 0:
            raise DiligenceChangeRefused(
                listed(
                    f"query {query_id} is not a query of {company}'s open engagement; nothing "
                    "proposed",
                    company,
                    "queries",
                )
            )
    if finding_id is not None:
        found = con.execute(
            "SELECT count(*) FROM findings WHERE finding_id = ?", [finding_id]
        ).fetchone()
        if found is None or found[0] == 0:
            raise DiligenceChangeRefused(
                listed(
                    f"finding {finding_id} of {company} does not exist; nothing proposed",
                    company,
                    "findings",
                )
            )


def _require_live_evidence(
    con: duckdb.DuckDBPyConnection, company: str, row: dict[str, Any]
) -> None:
    """E805 when the adjustment's only evidence is a withdrawn query or a finding that is resolved
    or superseded: neither is a live difference, so it cannot back an accepted adjustment."""
    dead = con.execute(
        f"SELECT count(*) FROM adjustments a WHERE adj_id = ? AND {NO_LIVE_EVIDENCE}",
        [row["adj_id"]],
    ).fetchone()
    if dead is not None and dead[0]:
        raise DiligenceChangeRefused(
            f"adjustment {row['adj_id']} of {company} has no live evidence: {evidence_text(row)} "
            "(a withdrawn query, a query whose reconciliation lines a later run changed, or a "
            "resolved or superseded finding is not evidence). Give it "
            f"evidence in a new proposal (`fin adjust propose {company} ...`) or reject it. "
            "Nothing changed"
        ).with_context(adj_id=row["adj_id"], query_id=row["query_id"], finding_id=row["finding_id"])


def _require_recast_cost(con: duckdb.DuckDBPyConnection, company: str, row: dict[str, Any]) -> None:
    """E805 when the recast that proposed the adjustment moved revenue with no purchase cost beyond
    a small share: its EBITDA effect is not known."""
    found = con.execute(
        "SELECT note FROM recon_items WHERE recon_id = ? AND level = ?",
        [row["recast_recon_id"], COST_NOT_KNOWN],
    ).fetchone()
    if found is not None:
        raise DiligenceChangeRefused(
            f"adjustment {row['adj_id']} of {company} is not ready to accept: {found[0]}. Load the "
            f"purchases that are missing and run `fin recast run {company}` again, or reject it "
            "and propose one with the cost the user has. Nothing changed"
        ).with_context(adj_id=row["adj_id"])


DECIDED_FROM = {"accepted": "proposed", "rejected": "proposed", "withdrawn": "accepted"}
WITHDRAWN = "withdrawn after it was accepted: "
ZERO = Decimal("0.00")
VIEWS = ("investor", "seller", "both")


def below_ebitda(con: duckdb.DuckDBPyConnection) -> tuple[tuple[str, ...], str]:
    """The accounts EBITDA leaves out (the playbook rule ebitda_excludes, the same EBITDA as the
    metrics) and the rule as named."""
    found = values.read(con, "ebitda_excludes")
    items = cast(tuple[str, ...], found.value)
    return tuple(item.partition(":")[0] for item in items), values.note(found)


def resolve_effects(
    amount: Decimal | None, revenue_effect: Decimal | None, cost_effect: Decimal | None
) -> tuple[Decimal, Decimal, Decimal]:
    """(EBITDA effect, revenue effect, cost effect). Given an amount alone, it is a cost effect of
    minus the amount (an add-back lowers costs). Given a revenue or cost effect, the EBITDA effect
    is revenue minus cost, and an amount given too must equal it. E804 otherwise."""
    if revenue_effect is None and cost_effect is None:
        if amount is None:
            raise AdjustmentInvalid(
                "give --amount (the effect on EBITDA), or --revenue-effect and --cost-effect; "
                "nothing proposed"
            )
        return amount, ZERO, -amount
    revenue, cost = revenue_effect or ZERO, cost_effect or ZERO
    if amount is not None and amount != revenue - cost:
        raise AdjustmentInvalid(
            f"the EBITDA effect {amount} is not the revenue effect {revenue} minus the cost "
            f"effect {cost} ({revenue - cost}); nothing proposed"
        )
    return revenue - cost, revenue, cost


def _check_reclassification(
    run: Run,
    below: tuple[tuple[str, ...], str],
    category: str,
    account: str | None,
    from_account: str | None,
    moved_amount: Decimal | None,
    effects: tuple[Decimal, Decimal, Decimal],
) -> None:
    """E804 unless a cost-to-cost reclassification names two different cost accounts of the
    dictionary and a positive amount moved, and has no net effect."""
    if (from_account is None) != (moved_amount is None):
        raise AdjustmentInvalid("--from-account and --moved-amount go together; nothing proposed")
    if from_account is None:
        return
    if category != "reclassification":
        raise AdjustmentInvalid(
            f"--from-account is for the 'reclassification' category, not {category!r}; nothing "
            "proposed"
        )
    accounts = load_accounts(run.root)
    for name, value in (("--account", account), ("--from-account", from_account)):
        found = accounts.get(value) if value else None
        if (
            found is None
            or (found.statement, found.parent) != ("profit_and_loss", "total_expenses")
            or value in below[0]
        ):
            raise AdjustmentInvalid(
                f"{name} {value!r} must be a cost account within EBITDA (an expense of the profit "
                f"and loss that EBITDA does not leave out, {below[1]}; see `fin map accounts`); "
                "nothing proposed"
            )
    if account == from_account:
        raise AdjustmentInvalid("a reclassification needs two different accounts; nothing proposed")
    if moved_amount is not None and moved_amount <= 0:
        raise AdjustmentInvalid("--moved-amount must be positive; nothing proposed")
    if any(effects):
        raise AdjustmentInvalid(
            "a reclassification between cost accounts has no revenue, cost or EBITDA effect "
            "(it only moves cost); nothing proposed"
        )


@dataclass(frozen=True)
class Evidence:
    """What backs an adjustment: a query, a finding and/or a source reference."""

    query_id: int | None = None
    finding_id: int | None = None
    source_ref: str | None = None
    recast_recon_id: int | None = None


NO_EVIDENCE = Evidence()


def propose(  # NOSONAR  # noqa: PLR0913
    run: Run,
    company: str,
    *,
    period: str,
    scope: str,
    category: str,
    view: str,
    description: str,
    amount: Decimal | None = None,
    revenue_effect: Decimal | None = None,
    cost_effect: Decimal | None = None,
    account: str | None = None,
    from_account: str | None = None,
    moved_amount: Decimal | None = None,
    evidence: Evidence = NO_EVIDENCE,
) -> dict[str, Any]:
    """Propose an adjustment. E804 without evidence, for a category not in config.toml, a period
    not in the engagement, an account not in the dictionary, effects that do not add up
    (`resolve_effects`) or a reclassification that is not valid (`_check_reclassification`);
    E805 for an unknown query or finding. `view` (VIEWS) is required: E804 otherwise."""
    effects = resolve_effects(amount, revenue_effect, cost_effect)
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        source = checked(con, run.root, engagement["engagement_id"], evidence.source_ref)
        evidence = replace(evidence, source_ref=source)
        return propose_in(
            run,
            con,
            company,
            engagement,
            effects,
            period=period,
            scope=scope,
            category=category,
            view=view,
            description=description,
            account=account,
            from_account=from_account,
            moved_amount=moved_amount,
            evidence=evidence,
        )


def check_in(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    effects: tuple[Decimal, Decimal, Decimal],
    *,
    period: str,
    category: str,
    view: str,
    account: str | None = None,
    from_account: str | None = None,
    moved_amount: Decimal | None = None,
    evidence: Evidence = NO_EVIDENCE,
) -> None:
    """The checks of `propose_in`, writing nothing (`fin adjust import` checks every row before
    it adds any). E804, E805 as `propose`."""
    if view not in VIEWS:
        raise AdjustmentInvalid(
            f"an adjustment is labelled investor, seller or both, not {view!r}; nothing proposed"
        ).with_context(view=view)
    if evidence.query_id is None and evidence.finding_id is None and not evidence.source_ref:
        raise AdjustmentInvalid(
            "an adjustment needs evidence: --query, --finding or --source; nothing proposed"
        )
    categories = cast(tuple[str, ...], values.read(con, "adjustment_categories").value)
    if category not in categories:
        raise AdjustmentInvalid(
            f"category {category!r} is not one of the playbook rule adjustment_categories "
            f"({', '.join(categories)}); nothing proposed"
        )
    periods = engagement["periods"].split(",")
    if period not in periods:
        raise AdjustmentInvalid(
            f"period {period} is not in the engagement ({engagement['periods']}); nothing proposed"
        )
    if account is not None and account not in load_accounts(run.root):
        raise AdjustmentInvalid(
            f"account {account!r} is not in the dictionary (`fin map accounts`); nothing proposed"
        )
    _check_reclassification(
        run, below_ebitda(con), category, account, from_account, moved_amount, effects
    )
    _check_links(con, engagement, company, evidence.query_id, evidence.finding_id)


def propose_in(  # NOSONAR  # noqa: PLR0913
    run: Run,
    con: duckdb.DuckDBPyConnection,
    company: str,
    engagement: dict[str, Any],
    effects: tuple[Decimal, Decimal, Decimal],
    *,
    period: str,
    scope: str,
    category: str,
    view: str,
    description: str,
    account: str | None = None,
    from_account: str | None = None,
    moved_amount: Decimal | None = None,
    evidence: Evidence = NO_EVIDENCE,
) -> dict[str, Any]:
    """`propose` in the caller's transaction: `check_in`, then the insert (`effects` as
    `resolve_effects` gives them)."""
    check_in(
        run,
        con,
        company,
        engagement,
        effects,
        period=period,
        category=category,
        view=view,
        account=account,
        from_account=from_account,
        moved_amount=moved_amount,
        evidence=evidence,
    )
    query_id, finding_id, source_ref = evidence.query_id, evidence.finding_id, evidence.source_ref
    now = utcnow()
    row = {
        "engagement_id": engagement["engagement_id"],
        "period": period,
        "scope": scope,
        "category": category,
        "view": view,
        "account": account,
        "amount": effects[0],
        "revenue_effect": effects[1],
        "cost_effect": effects[2],
        "from_account": from_account,
        "moved_amount": moved_amount,
        "description": description,
        "query_id": query_id,
        "finding_id": finding_id,
        "source_ref": source_ref or None,
        "recast_recon_id": evidence.recast_recon_id,
        "status": "proposed",
        "created_run_id": run.run_id,
        "created_at": now,
        "status_run_id": run.run_id,
        "status_at": now,
    }
    new = con.execute(
        f"INSERT INTO adjustments ({', '.join(row)}) "
        f"VALUES ({', '.join('?' for _ in row)}) RETURNING adj_id",
        list(row.values()),
    ).fetchone()
    assert new is not None
    record_event(run, company, con, "adjustment", new[0])
    return _get(con, engagement, company, new[0])


def decide(
    run: Run, company: str, ids: list[int], status: str, reason: str | None = None
) -> list[dict[str, Any]]:
    """Accept or reject proposed adjustments, or withdraw accepted ones (each is then rejected, its
    reason saying so), all or none. `status` is a key of DECIDED_FROM. E801 unless gate G2 (and G1
    before it) is approved; E805 for an unknown id or one in another status."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        verbs = {"accepted": "accept", "rejected": "reject", "withdrawn": "withdraw"}
        command = f"fin adjust {verbs[status]}"
        before = DECIDED_FROM[status]
        gates.require(gates.context(con, run.root, company), "G2", command)
        for row in [_get(con, engagement, company, adj_id) for adj_id in ids]:
            if row["status"] != before:
                undo = (
                    f" (`fin adjust withdraw {company} {row['adj_id']} --reason ...` takes it back)"
                    if row["status"] == "accepted"
                    else ""
                )
                raise DiligenceChangeRefused(
                    f"adjustment {row['adj_id']} of {company} is {row['status']}; only "
                    f"{'an' if before == 'accepted' else 'a'} {before} adjustment can be "
                    f"{status}{undo}. Nothing changed"
                )
            if status == "accepted":
                _require_live_evidence(con, company, row)
                _require_recast_cost(con, company, row)
        kept, why = status, reason
        if status == "withdrawn":
            kept, why = "rejected", f"{WITHDRAWN}{reason}"
        for adj_id in ids:
            con.execute(
                "UPDATE adjustments SET status = ?, reason = ?, status_run_id = ?, status_at = ? "
                "WHERE adj_id = ?",
                [kept, why, run.run_id, utcnow(), adj_id],
            )
            record_event(run, company, con, "adjustment", adj_id)
        return [_get(con, engagement, company, adj_id) for adj_id in ids]


def list_adjustments(run: Run, company: str, status: str | None = None) -> list[dict[str, Any]]:
    """The open engagement's adjustments (only those in `status` when given), by id."""
    with company_database(run, company) as con:
        engagement = require_open(con, company)
        only = "" if status is None else " AND status = ?"
        return fetch_dicts(
            con,
            f"SELECT * FROM adjustments WHERE engagement_id = ?{only} ORDER BY adj_id",
            [engagement["engagement_id"], *([] if status is None else [status])],
        )


def evidence_text(row: dict[str, Any]) -> str:
    """An adjustment's evidence: 'query 3; finding 7; source walk.xlsx Adjustments!G5'."""
    return "; ".join(
        f"{name} {value}"
        for name, value in (
            ("query", row["query_id"]),
            ("finding", row["finding_id"]),
            ("source", row["source_ref"]),
        )
        if value is not None
    )


def _direction(amount: Decimal) -> str:
    return "" if amount == 0 else f" ({'raises' if amount > 0 else 'lowers'} EBITDA)"


def format_adjustment(row: dict[str, Any]) -> str:
    account = f" {row['account']}" if row["account"] else ""
    if row["from_account"]:
        account = f" {row['from_account']} -> {row['account']} {rupees(row['moved_amount'])} moved,"
    evidence = evidence_text(row)
    lines = [
        f"#{row['adj_id']} {row['status']} {row['period']} {row['scope']} {row['category']} "
        f"({row['view']} view)"
        f"{account} {rupees(row['amount'])}{_direction(row['amount'])}: {row['description']}",
        f"    evidence: {evidence}",
    ]
    if row["revenue_effect"] != 0 or (row["cost_effect"] + row["amount"]) != 0:
        lines.append(
            f"    effects: revenue {rupees(row['revenue_effect'])}, "
            f"costs {rupees(row['cost_effect'])}, EBITDA {rupees(row['amount'])}"
        )
    if row["reason"] is not None:
        lines.append(f"    reason: {row['reason']}")
    return "\n".join(lines)

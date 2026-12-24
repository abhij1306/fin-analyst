"""The decisions only the user takes: confirm, reject or change mappings, accept findings, move
queries, accept or reject adjustments, approve a gate, mark FDD findings final or draft, confirm or
reject provision ledgers, accept or reject net debt items and state a payroll file's unit. The CLI
commands and `fin view apply` (the deal page's presses, `fin.view.actions`) call these. `via`
("cli" or "page") is recorded in the run's arguments with `actor` (`fin.actor`); everything else
in the run record is the same whichever called."""

from pathlib import Path
from typing import Any

from fin import findings_grouped
from fin.audit.errors import DiligenceChangeRefused, FindingNotOpen, InvalidMapping
from fin.audit.logger import Run
from fin.backup import backup
from fin.diligence import adjustments, gates, netdebt_items, payroll, provisions, queries
from fin.diligence.engagement import company_database, require_open
from fin.fdd import findings as fdd
from fin.findings import accept, open_ids, recheck_held
from fin.ids import Ids, chosen, left_out, logged, spelled
from fin.map import review, review_confirm
from fin.map.dictionary import STATEMENTS
from fin.output.listed import counted
from fin.paths import company_db_path, dictionary_db_path
from fin.reconcile.store import stale_queries
from fin.reference import lines as reference_lines
from fin.services.result import ActionResult, perform

QUERY_COMMANDS = {
    "approved": "query approve",
    "sent": "query sent",
    "closed": "query close",
    "withdrawn": "query withdraw",
}
ADJUSTMENT_COMMANDS = {
    "accepted": "adjust accept",
    "rejected": "adjust reject",
    "withdrawn": "adjust withdraw",
}


def _back_up(run: Run, company: str, *, dictionary: bool = False) -> None:
    """Copy the company database (and the shared dictionary for a mapping decision) to
    `backups/<run_id>/` before a statement-side decision changes it, as the diligence decisions do
    through `company_database(write=True)`."""
    paths = [company_db_path(run.root, company)]
    if dictionary:
        paths.append(dictionary_db_path(run.root))
    for path in paths:
        if path.is_file():
            backup(run.root, path, run)


def _rechecked(run: Run, company: str, changed: set[int]) -> list[str]:
    """Check held documents and those in `changed` again. One line per document checked."""
    rechecked = recheck_held(run, company, changed)
    return [
        f"doc_id {doc['doc_id']} {doc['file']} checked again: {doc['open']} open "
        f"findings, {doc['status']}"
        for doc in rechecked
    ]


def confirm_mappings(
    root: Path,
    company: str,
    ids: Ids,
    *,
    via: str,
    actor: str,
    account: str | None = None,
    scope: str = "company",
    name: str | None = None,
    parent: str | None = None,
    each: bool = False,
) -> ActionResult:
    """`fin review confirm`: confirm items (a low-confidence one only on its own or with `each`,
    `fin.map.review_confirm`), then check held and changed documents again and rebuild the shared
    metrics when figures changed."""

    def body(run: Run) -> list[str]:
        _back_up(run, company, dictionary=True)
        done = review_confirm.confirm(
            run, company, ids, account, scope, name, parent, actor=actor, each=each
        )
        numbers = [i for i, _ in done.items]
        lines = counted(
            [f"#{i} confirmed ({scope} scope); {facts} facts updated" for i, facts in done.items],
            f"{len(numbers)} labels confirmed ({scope} scope): {spelled(numbers)}",
        )
        if done.skipped:
            lines.append(
                f"#{spelled([item['id'] for item in done.skipped])} not confirmed: confidence "
                f"below {review_confirm.BULK_CONFIDENCE}; confirm each on its own or with --each"
            )
        lines += left_out(ids, done.bare)
        return lines + _rechecked(run, company, done.doc_ids)

    args = {"company": company, "ids": logged(ids), "account": account, "scope": scope}
    args |= {"name": name, "parent": parent, "each": each, "via": via, "actor": actor}
    return perform(root, "review confirm", args, body)


def _set_mapping(
    run: Run, company: str, key: tuple[str, str, str], account: str, actor: str
) -> list[str]:
    """Map the label for the company, apply it to the facts already loaded and check their
    documents again: no re-ingest."""
    statement, section, label = key
    if statement not in STATEMENTS:
        raise InvalidMapping(f"statement must be one of {', '.join(STATEMENTS)}")
    _back_up(run, company, dictionary=True)
    outcome = review.set_mapping(run, company, statement, label, account, section, actor=actor)
    where = f" under {section!r}" if section else ""
    head = f"{company}: {statement} {label!r}{where} -> {account} ({outcome})"
    if not company_db_path(run.root, company).is_file():
        return [f"{head}; no documents loaded yet"]
    facts, changed = review_confirm.remap_facts(run, company, statement, section, label, account)
    review.write_pending(run, company)
    lines = [f"{head}; {facts} loaded facts in {len(changed)} documents now use it"]
    return lines + _rechecked(run, company, changed)


def set_mapping(
    root: Path,
    company: str,
    key: tuple[str, str, str],
    account: str,
    *,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin map set`: `key` is (statement, section, label as written)."""
    statement, section, label = key
    args = {"company": company, "statement": statement, "label": label, "account": account}
    args |= {"section": section, "via": via, "actor": actor}
    return perform(
        root, "map set", args, lambda run: _set_mapping(run, company, key, account, actor)
    )


def reject_mappings(root: Path, company: str, ids: Ids, *, via: str, actor: str) -> ActionResult:
    """`fin review reject`: the items' facts stay unconfirmed."""

    def body(run: Run) -> list[str]:
        _back_up(run, company, dictionary=True)
        picked = review.reject(run, company, ids, actor=actor)
        lines = [f"#{item_id} rejected" for item_id in picked]
        return counted(lines, f"{len(picked)} labels rejected: {spelled(picked)}")

    args = {"company": company, "ids": logged(ids), "via": via, "actor": actor}
    return perform(root, "review reject", args, body)


def accept_findings(
    root: Path,
    company: str,
    ids: Ids,
    *,
    via: str,
    actor: str,
    of: tuple[str | None, str | None] | None = None,
    rows: bool = False,
) -> ActionResult:
    """`fin findings accept`: save as is; a held document with no open findings left is loaded.
    `of`: every open finding of (file name, kind), either None for any, instead of `ids`; `rows`:
    `ids` name rows of the deal page, each with every finding it stands for
    (`fin.findings_grouped`)."""

    def body(run: Run) -> list[str]:
        if of:
            given = findings_grouped.open_ids(run, company, *of)
        else:
            given = chosen(ids, open_ids(run, company), FindingNotOpen)
        given = findings_grouped.whole(run, company, given) if rows else given
        _back_up(run, company)
        lines = [f"{len(given):,} findings accepted"] if len(given) > len(ids) else []
        for doc in accept(run, company, given):
            where = (
                f"doc_id {doc['doc_id']}" if "doc_id" in doc else f"source file_id {doc['file_id']}"
            )
            lines.append(
                f"{company}/{doc['file']} ({where}): {doc['status']}, "
                f"{doc['open']} open findings left"
            )
        return lines

    args: dict[str, Any] = {"company": company, "ids": logged(ids), "via": via, "actor": actor}
    args |= {"file": of[0], "kind": of[1]} if of else {}
    return perform(root, "findings accept", args, body)


def set_query_status(
    root: Path,
    company: str,
    ids: Ids,
    target: str,
    *,
    via: str,
    actor: str,
    reason: str | None = None,
) -> ActionResult:
    """`fin query approve|sent|close|withdraw`: `target` is a key of QUERY_COMMANDS; a withdrawal
    carries the user's reason."""

    def body(run: Run) -> list[str]:
        waiting = queries.movable(run, company, target)
        picked = chosen(ids, waiting, DiligenceChangeRefused)
        rows = queries.set_status(run, company, picked, target, note=reason)
        return counted(
            [queries.said(row) for row in rows],
            f"{len(picked)} queries {target}: {spelled(picked)}",
        )

    args: dict[str, Any] = {
        "company": company,
        "ids": logged(ids),
        "reason": reason,
        "via": via,
        "actor": actor,
    }
    return perform(root, QUERY_COMMANDS[target], args, body)


def withdraw_stale(root: Path, company: str, *, via: str, actor: str, reason: str) -> ActionResult:
    """`fin query withdraw --stale`: every draft or approved query that holds a line its
    reconciliation's latest run changed or no longer has."""

    def body(run: Run) -> list[str]:
        with company_database(run, company) as con:
            ids = stale_queries(con, require_open(con, company)["engagement_id"])
        if not ids:
            return ["no stale queries: nothing withdrawn"]
        rows = queries.set_status(run, company, ids, "withdrawn", note=reason)
        return [queries.said(row) for row in rows]

    args = {"company": company, "stale": True, "reason": reason, "via": via, "actor": actor}
    return perform(root, QUERY_COMMANDS["withdrawn"], args, body)


def decide_adjustments(
    root: Path,
    company: str,
    ids: Ids,
    target: str,
    *,
    via: str,
    actor: str,
    reason: str | None = None,
) -> ActionResult:
    """`fin adjust accept|reject|withdraw`: `target` is a key of ADJUSTMENT_COMMANDS; a rejection
    and a withdrawal carry the user's reason."""

    def body(run: Run) -> list[str]:
        waiting = adjustments.list_adjustments(run, company, adjustments.DECIDED_FROM[target])
        picked = chosen(ids, [row["adj_id"] for row in waiting], DiligenceChangeRefused)
        rows = adjustments.decide(run, company, picked, target, reason)
        return [adjustments.format_adjustment(row) for row in rows]

    args: dict[str, Any] = {
        "company": company,
        "ids": logged(ids),
        "reason": reason,
        "via": via,
        "actor": actor,
    }
    return perform(root, ADJUSTMENT_COMMANDS[target], args, body)


def approve_gate(root: Path, company: str, gate: str, *, via: str, actor: str) -> ActionResult:
    """`fin gate approve`: `gate` is one of gates.NAMES (the caller checks it)."""

    def body(run: Run) -> list[str]:
        return [f"{company}: {gates.format_gate(gates.approve(run, company, gate))}"]

    return perform(
        root, "gate approve", {"company": company, "gate": gate, "via": via, "actor": actor}, body
    )


def mark_fdd_findings(
    root: Path, company: str, ids: list[int], *, via: str, actor: str, undo: bool = False
) -> ActionResult:
    """`fin fdd finding final [--undo]`: mark draft findings final, or return final ones to
    draft."""

    def body(run: Run) -> list[str]:
        rows = fdd.set_status(run, company, ids, "draft" if undo else "final")
        return [fdd.format_finding(row) for row in rows] or ["no FDD findings"]

    args = {"company": company, "ids": ids, "undo": undo, "via": via, "actor": actor}
    return perform(root, "fdd finding final", args, body)


def decide_reference_lines(
    root: Path, company: str, ids: list[int], target: str, *, via: str, actor: str
) -> ActionResult:
    """`fin reference confirm|reject`: `target` is "confirmed" or "rejected"."""

    def body(run: Run) -> list[str]:
        _back_up(run, company)
        rows = reference_lines.decide(run, company, ids, target, actor=actor)
        return [reference_lines.format_line(row) for row in rows]

    command = "reference confirm" if target == "confirmed" else "reference reject"
    return perform(
        root, command, {"company": company, "ids": ids, "via": via, "actor": actor}, body
    )


PROVISION_COMMANDS = {"confirmed": "provisions confirm", "rejected": "provisions reject"}
NETDEBT_ITEM_COMMANDS = {"accepted": "netdebt item accept", "rejected": "netdebt item reject"}


def decide_provision_ledgers(
    root: Path, company: str, ids: list[int], target: str, *, via: str, actor: str
) -> ActionResult:
    """`fin provisions confirm|reject`: `target` is "confirmed" or "rejected" (E921 for an id not
    waiting for it)."""

    def body(run: Run) -> list[str]:
        rows = provisions.decide(run, company, ids, target)
        return [provisions.format_ledger(row) for row in rows]

    args = {"company": company, "ids": ids, "via": via, "actor": actor}
    return perform(root, PROVISION_COMMANDS[target], args, body)


def decide_netdebt_items(
    root: Path,
    company: str,
    ids: list[int],
    target: str,
    *,
    via: str,
    actor: str,
    reason: str | None = None,
) -> ActionResult:
    """`fin netdebt item accept|reject`: `target` is "accepted" or "rejected" (with the reason;
    E933 without one, or for an item not proposed)."""

    def body(run: Run) -> list[str]:
        rows = netdebt_items.decide(run, company, ids, target, reason)
        return [netdebt_items.format_item(row) for row in rows]

    args = {"company": company, "ids": ids, "reason": reason, "via": via, "actor": actor}
    return perform(root, NETDEBT_ITEM_COMMANDS[target], args, body)


def confirm_payroll_unit(
    root: Path,
    company: str,
    files: list[str],
    *,
    unit: str,
    months: int | None = None,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin payroll confirm-unit`: the unit the user says loaded payroll files (each its name or
    file_id) are in; `unit` is annual or monthly, `months` how many months'
    pay each amount adds up (a part year's file). E803, E820 as the command."""

    def body(run: Run) -> list[str]:
        return payroll.confirm_unit(run, company, files, unit, months)

    args = {"company": company, "files": files, "unit": unit, "months": months}
    args |= {"via": via, "actor": actor}
    return perform(root, "payroll confirm-unit", args, body)

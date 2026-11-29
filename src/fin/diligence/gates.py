"""Gates (`fin gate status|approve`): checkpoints of an engagement that only the user approves.

A gate has a checklist fin evaluates and inputs: the rows its checklist depends on. Approving it
(`fin gate approve`, only when its checklist passes and every earlier gate is approved) appends a
row to `gate_approvals` (db/schema/diligence.sql) with the sha256 of its inputs, and a `gate` row to
the audit table `diligence_events`. A gate is then

    approved  the hash of its inputs now equals the one recorded at its latest approval, its
              checklist passes, and every earlier gate is approved;
    reopened  approved before, but its inputs changed since, its checklist fails now (a change its
              inputs do not cover), or an earlier gate is not approved;
    open      never approved.

So a gate reopens on its own when the data under it changes. Commands a gate unlocks refuse with
E801 until it is approved (`require`), checked in the same transaction as their change. In a data
folder whose config.toml says [diligence] gates = "off" (a test run, owner 2026-11-29) `require`
lets them through; the checklists, states and approvals stay as they are, and every surface shows
`off_note`.

Gates in this build (docs/product.md):
    G1 Ingestion    every annual period in scope has figures in current_facts (a loaded document,
                    mapped and confirmed: what the metrics use), no held documents, no mapping
                    items waiting for review (the figures the user stated are listed for the user
                    to see, and do not fail it); and the trial balance checks
                    (`fin.diligence.tb_checks`), once a payroll file is loaded its unit confirmed by
                    the user (`fin.diligence.payroll`) and, once a bank statement is loaded, every
                    bank parse tying (`fin.diligence.bank_checks`). Its inputs are the
                    periods, the documents, the mapping items, the stated figures and the
                    figures (every current_facts value by account, period and scope), so a
                    changed figure
                    (a re-ingest, a review that maps a line, a figure the user states, a
                    correction with `fin fact correct`, also listed) reopens it, and
                    the trial balance inputs (source files, ledger mappings, reconciliations) and
                    the bank statements and their findings;
    G2 Reconciliation no query in draft: every query's wording is reviewed. Its inputs are each
                    query's id, wording and whether it is a draft, so a new or edited query
                    reopens it; sending, answering, closing or withdrawing an approved one does
                    not. Unlocks `fin adjust accept|reject`;
    G3 Recast       once a sales register is loaded, for every annual period: the recast ran on the
                    current data, every sales invoice at or above the threshold without service
                    dates is in a query, and the period's recast difference has a proposed or
                    decided `recast` adjustment (`fin.reconcile.recast_checks`). Its inputs are each
                    period's run, the undated lines and their queries and the recast adjustments.
                    Unlocks approving G4;
    G4 Adjustments  no proposed adjustment, and every accepted one has evidence; no FDD proposal
                    waiting for the user (`fin.fdd.gate_checks`). Its inputs are each
                    adjustment's status, effects (EBITDA, revenue, cost, the accounts of a
                    reclassification and the amount moved), period and evidence, and the FDD
                    proposal tables (net debt items and classes, findings, tax classes, related
                    party links). Unlocks `fin engagement close`.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import GateNotApproved, GateNotReady
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence import bank_checks, payroll, tb_checks
from fin.diligence.engagement import company_database, require_open
from fin.fdd import gate_checks as fdd_gate_checks
from fin.map.review import open_items, read_pending
from fin.reconcile import checks as reconcile_checks
from fin.reconcile import recast_checks
from fin.wording import Worded, gates_off

Line = tuple[bool, str]


@dataclass(frozen=True)
class Context:
    """What a gate reads: the company database, the open engagement and the company's mapping
    items waiting for review (review/<company>/pending.json), and whether `require` enforces the
    gates (config.toml [diligence] gates)."""

    con: duckdb.DuckDBPyConnection
    company: str
    engagement: dict[str, Any]
    pending: list[dict[str, Any]]
    enforced: bool = True


@dataclass(frozen=True)
class Gate:
    name: str
    title: str
    unlocks: str
    checklist: Callable[[Context], list[Line]]
    inputs: Callable[[Context], dict[str, Any]]


def context(con: duckdb.DuckDBPyConnection, root: Path, company: str) -> Context:
    """The context of the company's open engagement. E803 when there is none."""
    engagement = require_open(con, company)
    pending = open_items(read_pending(root, company))
    return Context(con, company, engagement, pending, enforced(root))


def enforced(root: Path) -> bool:
    """False when the data folder's config.toml says [diligence] gates = "off" (E002 for any value
    but "on" or "off")."""
    return load_config(root).diligence_gates == "on"


def off_note(root: Path) -> Worded | None:
    """The line each gate surface shows while the gates are off for this data folder, else None."""
    return None if enforced(root) else gates_off()


def digest(value: Any) -> str:
    """sha256 of a value as canonical JSON (keys sorted; dates and decimals as text)."""
    text = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rows(ctx: Context, sql: str, params: list[Any] | None = None) -> list[list[Any]]:
    return [list(row) for row in ctx.con.execute(sql, params or []).fetchall()]


def _ids(rows: list[list[Any]]) -> str:
    return ", ".join(f"#{row[0]}" for row in rows)


def _periods(ctx: Context) -> list[str]:
    return ctx.engagement["periods"].split(",")


def _data_checklist(ctx: Context) -> list[Line]:
    covered = {
        period
        for (period,) in ctx.con.execute(
            "SELECT DISTINCT period FROM current_facts WHERE doc_id IS NOT NULL"
        ).fetchall()
    }
    lines = [
        (True, f"{period}: a loaded document has mapped figures for it")
        if period in covered
        else (False, f"{period}: no loaded document has mapped figures for it")
        for period in _periods(ctx)
    ]
    held = _rows(
        ctx, "SELECT doc_id, file_name FROM documents WHERE status = 'held' ORDER BY doc_id"
    )
    if held:
        files = ", ".join(f"doc_id {doc_id} {name}" for doc_id, name in held)
        lines.append((False, f"held documents: {files} (`fin findings list {ctx.company}`)"))
    else:
        lines.append((True, "no held documents"))
    if ctx.pending:
        lines.append(
            (
                False,
                f"{len(ctx.pending)} mapping items waiting for review "
                f"(`fin review list {ctx.company}`)",
            )
        )
    else:
        lines.append((True, "no mapping items waiting for review"))
    lines.append(_stated_line(ctx))
    lines.append(_corrected_line(ctx))
    return lines + tb_checks.checklist(ctx) + payroll.checklist(ctx) + bank_checks.checklist(ctx)


_STATED_SQL = """
SELECT stated_id, account, period, scope, value, reason FROM stated_now ORDER BY stated_id
"""


def _stated_line(ctx: Context) -> Line:
    """The figures the user stated (fin.facts), listed for the user to see before approving. A
    stated figure is allowed in an engagement, so the line passes either way."""
    stated = _rows(ctx, _STATED_SQL)
    if not stated:
        return (True, "no figures stated by the user")
    figures = "; ".join(
        f"#{i} {account} {period} {scope} {value}: {reason}"
        for i, account, period, scope, value, reason in stated
    )
    return (True, f"figures stated by the user, not from a document: {figures} (`fin fact list "
            f"{ctx.company}`)")  # fmt: skip


_CORRECTED_SQL = """
SELECT correction_id, fact_id, account, period, scope, original_value, value, reason
FROM corrected_now ORDER BY correction_id
"""


def _corrected_line(ctx: Context) -> Line:
    """The figures corrected after fin misread them (`fin fact correct`), listed for the user to
    see before approving. Correcting fin's own reading is allowed, so the line passes."""
    corrected = _rows(ctx, _CORRECTED_SQL)
    if not corrected:
        return (True, "no figures corrected after fin read them")
    figures = "; ".join(
        f"#{i} fact {fact} {account} {period} {scope} {before} -> {after}: {reason}"
        for i, fact, account, period, scope, before, after, reason in corrected
    )
    return (True, f"figures corrected after fin misread them: {figures} (`fin fact list "
            f"{ctx.company}`)")  # fmt: skip


def _data_inputs(ctx: Context) -> dict[str, Any]:
    return {
        "periods": _periods(ctx),
        "documents": _rows(ctx, "SELECT doc_id, sha256, status FROM documents ORDER BY doc_id"),
        "figures": _rows(
            ctx,
            "SELECT account, period, scope, value FROM current_facts "
            "ORDER BY account, period, scope",
        ),
        "stated figures": _rows(ctx, "SELECT stated_id, reason FROM stated_now ORDER BY stated_id"),
        "corrected figures": _rows(
            ctx, "SELECT correction_id, fact_id, value, reason FROM corrected_now ORDER BY 1"
        ),
        "mapping items": sorted(
            [item["id"], item["status"], item["statement"], item["section"], item["label"]]
            for item in ctx.pending
        ),
        **tb_checks.inputs(ctx),
        **payroll.inputs(ctx),
        **bank_checks.inputs(ctx),
    }


def _queries_checklist(ctx: Context) -> list[Line]:
    drafts = _rows(
        ctx,
        "SELECT query_id FROM accountant_queries WHERE engagement_id = ? AND status = 'draft' "
        "ORDER BY query_id",
        [ctx.engagement["engagement_id"]],
    )
    if not drafts:
        return [(True, "no queries in draft")]
    return [
        (
            False,
            f"queries in draft: {_ids(drafts)} (approve or withdraw them: "
            f"`fin query list {ctx.company} --status draft`)",
        )
    ]


def _queries_inputs(ctx: Context) -> dict[str, Any]:
    return {
        "queries": _rows(
            ctx,
            "SELECT query_id, question, status = 'draft' FROM accountant_queries "
            "WHERE engagement_id = ? ORDER BY query_id",
            [ctx.engagement["engagement_id"]],
        )
    }


def _reconciliation_checklist(ctx: Context) -> list[Line]:
    return _queries_checklist(ctx) + reconcile_checks.checklist(ctx)


def _reconciliation_inputs(ctx: Context) -> dict[str, Any]:
    return {**_queries_inputs(ctx), **reconcile_checks.inputs(ctx)}


def _recast_checklist(ctx: Context) -> list[Line]:
    return recast_checks.checklist(ctx)


def _recast_inputs(ctx: Context) -> dict[str, Any]:
    return recast_checks.inputs(ctx)


NO_LIVE_EVIDENCE = (
    "coalesce(a.source_ref, '') = '' "
    "AND NOT EXISTS (SELECT 1 FROM accountant_queries q WHERE q.query_id = a.query_id "
    "AND q.status <> 'withdrawn') "
    "AND NOT EXISTS (SELECT 1 FROM findings f WHERE f.finding_id = a.finding_id "
    "AND f.status IN ('open', 'accepted'))"
)


def _adjustments_checklist(ctx: Context) -> list[Line]:
    engagement_id = ctx.engagement["engagement_id"]
    proposed = _rows(
        ctx,
        "SELECT adj_id FROM adjustments WHERE engagement_id = ? AND status = 'proposed' "
        "ORDER BY adj_id",
        [engagement_id],
    )
    bare = _rows(
        ctx,
        "SELECT adj_id FROM adjustments a WHERE engagement_id = ? AND status = 'accepted' "
        f"AND {NO_LIVE_EVIDENCE} ORDER BY adj_id",
        [engagement_id],
    )
    lines = [
        (True, "no proposed adjustments")
        if not proposed
        else (
            False,
            f"proposed adjustments: {_ids(proposed)} (accept or reject them: "
            f"`fin adjust list {ctx.company} --status proposed`)",
        ),
        (True, "every accepted adjustment has evidence")
        if not bare
        else (
            False,
            f"accepted adjustments without evidence: {_ids(bare)} (a withdrawn query or a "
            "resolved or superseded finding is not evidence)",
        ),
    ]
    return lines + fdd_gate_checks.checklist(ctx)


def _adjustments_inputs(ctx: Context) -> dict[str, Any]:
    return {
        "adjustments": _rows(
            ctx,
            "SELECT adj_id, status, amount, revenue_effect, cost_effect, category, account, "
            "from_account, moved_amount, period, scope, query_id, finding_id, source_ref "
            "FROM adjustments WHERE engagement_id = ? ORDER BY adj_id",
            [ctx.engagement["engagement_id"]],
        ),
        **fdd_gate_checks.inputs(ctx),
    }


GATES = (
    Gate("G1", "Ingestion", "approving G2", _data_checklist, _data_inputs),
    Gate(
        "G2",
        "Reconciliation",
        "`fin adjust accept|reject`",
        _reconciliation_checklist,
        _reconciliation_inputs,
    ),
    Gate("G3", "Recast", "approving G4", _recast_checklist, _recast_inputs),
    Gate(
        "G4",
        "Adjustments",
        "`fin engagement close`",
        _adjustments_checklist,
        _adjustments_inputs,
    ),
)
NAMES = tuple(gate.name for gate in GATES)


def _latest_approvals(ctx: Context) -> dict[str, dict[str, Any]]:
    rows = fetch_dicts(
        ctx.con,
        "SELECT * FROM gate_approvals WHERE engagement_id = ? "
        "QUALIFY row_number() OVER (PARTITION BY gate ORDER BY approval_id DESC) = 1",
        [ctx.engagement["engagement_id"]],
    )
    return {row["gate"]: row for row in rows}


def evaluate(ctx: Context) -> list[dict[str, Any]]:
    """Every gate in order: name, title, state (approved, reopened or open), reason (why it is
    reopened, else None), its checklist now, what it unlocks, and the hashes of its inputs now."""
    approvals = _latest_approvals(ctx)
    blocker: str | None = None
    result = []
    for gate in GATES:
        hashes = {name: digest(rows) for name, rows in gate.inputs(ctx).items()}
        input_hash = digest(hashes)
        checklist = gate.checklist(ctx)
        approval = approvals.get(gate.name)
        reason = None
        if approval is None:
            state = "open"
        elif approval["input_hash"] != input_hash:
            before = json.loads(approval["input_hashes"])
            changed = [name for name in hashes if before.get(name) != hashes[name]]
            state, reason = "reopened", f"changed since it was approved: {', '.join(changed)}"
        elif not all(ok for ok, _ in checklist):
            state, reason = "reopened", "its checklist fails now"
        elif blocker is not None:
            state, reason = "reopened", f"{blocker} is not approved"
        else:
            state = "approved"
        if state != "approved" and blocker is None:
            blocker = gate.name
        result.append(
            {
                "gate": gate.name,
                "title": gate.title,
                "state": state,
                "reason": reason,
                "checklist": [{"ok": ok, "text": text} for ok, text in checklist],
                "unlocks": gate.unlocks,
                "input_hash": input_hash,
                "input_hashes": hashes,
            }
        )
    return result


def _label(gate: dict[str, Any]) -> str:
    return f"gate {gate['gate']} ({gate['title']})"


def _state(gate: dict[str, Any]) -> str:
    return gate["state"] + (f" ({gate['reason']})" if gate["reason"] else "")


def require(ctx: Context, name: str, command: str) -> None:
    """E801 unless gate `name` and every gate before it are approved. Call it inside the
    transaction of the change the gate unlocks. With the gates off for the data folder
    (`ctx.enforced` False) it lets the change through and approves nothing."""
    if not ctx.enforced:
        return
    gates = evaluate(ctx)
    upto = gates[: NAMES.index(name) + 1]
    needed = upto[-1]
    for gate in upto:
        if gate["state"] == "approved":
            continue
        cause = "it is" if gate is needed else f"{_label(gate)} before it is"
        raise GateNotApproved(
            f"`{command}` needs {_label(needed)} approved; {cause} {_state(gate)}. Nothing "
            f"changed. See `fin gate status {ctx.company}`"
        )


def approve_in(run: Run, ctx: Context, name: str) -> dict[str, Any]:
    """Record the user's approval of gate `name` (in the caller's transaction). E802 when an
    earlier gate is not approved or its checklist fails."""
    gates = evaluate(ctx)
    index = NAMES.index(name)
    gate = gates[index]
    for earlier in gates[:index]:
        if earlier["state"] != "approved":
            raise GateNotReady(
                f"{_label(gate)} of {ctx.company} cannot be approved before {_label(earlier)}, "
                f"which is {_state(earlier)}; nothing approved. See `fin gate status "
                f"{ctx.company}`"
            )
    failing = [line["text"] for line in gate["checklist"] if not line["ok"]]
    if failing:
        raise GateNotReady(
            f"{_label(gate)} of {ctx.company} cannot be approved; its checklist fails: "
            f"{'; '.join(failing)}. Nothing approved"
        )
    new = ctx.con.execute(
        "INSERT INTO gate_approvals (engagement_id, gate, input_hash, input_hashes, checklist, "
        "approved_run_id, approved_at) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING approval_id",
        [
            ctx.engagement["engagement_id"],
            name,
            gate["input_hash"],
            json.dumps(gate["input_hashes"], sort_keys=True),
            json.dumps(gate["checklist"]),
            run.run_id,
            utcnow(),
        ],
    ).fetchone()
    assert new is not None
    [row] = fetch_dicts(ctx.con, "SELECT * FROM gate_approvals WHERE approval_id = ?", [new[0]])
    run.record(
        "diligence_events",
        {
            "company": ctx.company,
            "engagement_id": row["engagement_id"],
            "kind": "gate",
            "item_id": name,
            "status": "approved",
            "detail": json.dumps(row, default=str),
        },
    )
    return evaluate(ctx)[index]


def approve(run: Run, company: str, name: str) -> dict[str, Any]:
    """Approve gate `name` of the company's open engagement, in one transaction. E803 when there
    is no open engagement; E802 (nothing approved) when it is not ready."""
    with company_database(run, company, write=True) as con, transaction(con):
        return approve_in(run, context(con, run.root, company), name)


def gate_status(run: Run, company: str) -> dict[str, Any]:
    """The open engagement's gates, in order (`evaluate`). E803 when there is none."""
    with company_database(run, company) as con:
        ctx = context(con, run.root, company)
        return {
            "company": company,
            "engagement_id": ctx.engagement["engagement_id"],
            "invoice_due_days": ctx.engagement["invoice_due_days"],
            "gates": evaluate(ctx),
            "gates_off": None if ctx.enforced else gates_off(),
        }


def format_gate(gate: dict[str, Any]) -> str:
    lines = [f"{gate['gate']} {gate['title']}: {_state(gate)}"]
    lines += [
        f"    {'pass' if line['ok'] else 'FAIL'}: {line['text']}" for line in gate["checklist"]
    ]
    lines.append(f"    unlocks: {gate['unlocks']}")
    return "\n".join(lines)


def format_status(result: dict[str, Any]) -> str:
    head = f"{result['company']}: engagement #{result['engagement_id']}, gates in order"
    note = [result["gates_off"]] if result.get("gates_off") else []
    return "\n".join([head, *note, *map(format_gate, result["gates"])])

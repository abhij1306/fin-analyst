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
                    reopens it; sending, answering, closing or withdrawing it does not.
                    Unlocks `fin adjust accept|reject|withdraw`;
    G3 Recast       once a sales register is loaded, for every annual period: the recast ran on the
                    current data, every sales invoice at or above the threshold without service
                    dates is in a query, and the period's recast difference has a proposed or
                    decided `recast` adjustment (`fin.reconcile.recast_checks`). Its inputs are each
                    period's run, the undated lines and their queries and the recast adjustments.
                    Unlocks `fin engagement close` (when the engagement has queries or
                    adjustments).

The client asked for review stops on ingestion, reconciliation and recasting, and on sending
queries (docs/decisions/client-answers.md, "Gates"): those are G1-G3. There is no adjustments gate
(owner decision 1, 2026-11-30): what still waits for the user (proposed adjustments, accepted ones
whose evidence is withdrawn, FDD proposals) is the engagement's open items
(`fin.diligence.open_items`), which never block.
"""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import GateNotApproved, GateNotReady
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import (
    data_version,
    file_marker,
    recalled,
    remembered,
    transaction,
    unchanged,
    utcnow,
)
from fin.db.rows import fetch_dicts
from fin.diligence import bank_checks, payroll, tb_checks
from fin.diligence.engagement import company_database, require_open
from fin.diligence.gate_inputs import rule_rows
from fin.diligence.unavailable import NOT_AVAILABLE
from fin.map.review import open_items, read_pending
from fin.paths import dictionary_db_path, playbook_path
from fin.playbook import values
from fin.reconcile import checks as reconcile_checks
from fin.reconcile import recast_checks
from fin.wording import drafts_waiting, gate_before, gate_needed, gates_off

Line = tuple[bool, str]


@dataclass(frozen=True)
class Context:
    """What a gate reads: the company database, the open engagement and the company's mapping
    items waiting for review (review/<company>/pending.json), whether `require` enforces the
    gates (config.toml [diligence] gates), and the data folder (its playbook gives the recast its
    revenue timing rule; None in a context built by hand, which reads fin's defaults)."""

    con: duckdb.DuckDBPyConnection
    company: str
    engagement: dict[str, Any]
    pending: list[dict[str, Any]]
    enforced: bool = True
    root: Path | None = None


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
    return Context(con, company, engagement, pending, enforced(root), root)


def enforced(root: Path) -> bool:
    """False when the data folder's config.toml says [diligence] gates = "off" (E002 for any value
    but "on" or "off")."""
    return load_config(root).diligence_gates == "on"


def off_note(root: Path) -> str | None:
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
    added = _rows(ctx, "SELECT account, parent, sign FROM review_accounts ORDER BY account")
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
        "rules": rule_rows(ctx.con, "G1"),
        **({"added accounts": added} if added else {}),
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
            drafts_waiting(f"queries in draft: {_ids(drafts)}", ctx.company),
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
    return {
        **_queries_inputs(ctx),
        **reconcile_checks.inputs(ctx),
        "rules": rule_rows(ctx.con, "G2"),
    }


def _recast_checklist(ctx: Context) -> list[Line]:
    return recast_checks.checklist(ctx)


def _recast_inputs(ctx: Context) -> dict[str, Any]:
    return {**recast_checks.inputs(ctx), "rules": rule_rows(ctx.con, "G3")}


GATES = (
    Gate("G1", "Ingestion", "approving G2", _data_checklist, _data_inputs),
    Gate(
        "G2",
        "Reconciliation",
        "`fin adjust accept|reject|withdraw`",
        _reconciliation_checklist,
        _reconciliation_inputs,
    ),
    Gate("G3", "Recast", "`fin engagement close`", _recast_checklist, _recast_inputs),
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


def outside(root: Path | None) -> tuple[object, ...]:
    """The state of what a gate, or a reconciliation's current hash, reads outside the company
    database: the dictionary (the shared saved checks, the account tree) and the playbook (the
    recast's revenue timing)."""
    if root is None:
        return ()
    return data_version(dictionary_db_path(root)), file_marker(playbook_path(root))


def evaluate(ctx: Context) -> list[dict[str, Any]]:
    """Every gate in order: name, title, state (approved, reopened or open), reason (why it is
    reopened, else None), its checklist now, what it unlocks, and the hashes of its inputs now.
    Worked out once per state of the company database and of what `outside` names
    (`fin.db.conn.remembered`): the deal page, the plan and
    `fin status` read it once."""
    return remembered(ctx.con, _key(ctx, "gates"), lambda: _evaluate(ctx, True))


def states(ctx: Context) -> dict[str, str]:
    """Each gate's state as `evaluate` gives it, working out a gate's inputs and checklist only
    when its state depends on them (it is approved and every gate before it is): a gate never
    approved is open, one after a gate not approved is reopened. The tab counts and `fin status`
    read it, so a write does not make every page compute every gate. When `evaluate` was worked
    out for this state already, its states are read instead."""
    full = recalled(ctx.con, _key(ctx, "gates"))
    found = (
        full
        if isinstance(full, list)
        else remembered(ctx.con, _key(ctx, "gate states"), lambda: _evaluate(ctx, False))
    )
    return {gate["gate"]: gate["state"] for gate in found}


def _key(ctx: Context, what: str) -> tuple[object, ...]:
    return (
        what, ctx.company, digest(ctx.engagement), digest(ctx.pending), ctx.enforced,
        outside(ctx.root),
    )  # fmt: skip


def _evaluate(ctx: Context, full: bool) -> list[dict[str, Any]]:
    """The gates; without `full`, a gate whose state does not depend on its inputs has no
    hashes, checklist or reason worked out (`states`). The checklists and inputs read the same
    reconciliations; nothing writes in between, so each is worked out once (`unchanged`)."""
    with unchanged(ctx.con):
        return _gates(ctx, full)


def _gates(ctx: Context, full: bool) -> list[dict[str, Any]]:
    approvals = _latest_approvals(ctx)
    blocker: str | None = None
    result = []
    for gate in GATES:
        approval = approvals.get(gate.name)
        needed = full or (approval is not None and blocker is None)
        hashes = {name: digest(rows) for name, rows in gate.inputs(ctx).items()} if needed else {}
        input_hash = digest(hashes) if needed else None
        checklist = gate.checklist(ctx) if needed else []
        state, reason = _judge(approval, blocker, hashes, input_hash, checklist)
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


def _judge(
    approval: dict[str, Any] | None,
    blocker: str | None,
    hashes: dict[str, str],
    input_hash: str | None,
    checklist: list[Line],
) -> tuple[str, str | None]:
    """A gate's state and why it is reopened (None otherwise). `input_hash` is None when its
    inputs were not worked out: an approved gate after `blocker`, which is not approved."""
    if approval is None:
        return "open", None
    if input_hash is None:
        return "reopened", f"{blocker} is not approved"
    if approval["input_hash"] != input_hash:
        before = json.loads(approval["input_hashes"])
        changed = [name for name in hashes if before.get(name) != hashes[name]]
        return "reopened", f"changed since it was approved: {', '.join(changed)}"
    if not all(ok for ok, _ in checklist):
        return "reopened", "its checklist fails now"
    if blocker is not None:
        return "reopened", f"{blocker} is not approved"
    return "approved", None


def _label(gate: dict[str, Any]) -> str:
    return f"gate {gate['gate']} ({gate['title']})"


def _state(gate: dict[str, Any]) -> str:
    return gate["state"] + (f" ({gate['reason']})" if gate["reason"] else "")


def unmet(gates: list[dict[str, Any]], name: str) -> str | None:
    """What gate `name` still needs before a change it unlocks may run ("gate G2 (...) approved;
    it is open"), from the gates as `evaluate` returns them; None when it and every gate before
    it are approved. `require` refuses with it."""
    upto = gates[: NAMES.index(name) + 1]
    needed = upto[-1]
    for gate in upto:
        if gate["state"] != "approved":
            cause = "it is" if gate is needed else f"{_label(gate)} before it is"
            return f"{_label(needed)} approved; {cause} {_state(gate)}"
    return None


def require(ctx: Context, name: str, command: str) -> None:
    """E801 unless gate `name` and every gate before it are approved. Call it inside the
    transaction of the change the gate unlocks. With the gates off for the data folder
    (`ctx.enforced` False) it lets the change through and approves nothing."""
    if not ctx.enforced:
        return
    rest = unmet(evaluate(ctx), name)
    if rest is not None:
        raise GateNotApproved(gate_needed(command, rest, ctx.company))


def not_ready(gates: list[dict[str, Any]], name: str, company: str) -> str | None:
    """Why gate `name` cannot be approved now (E802's message), from the gates as `evaluate`
    returns them; None when it can. `approve_in` refuses with it and the deal page
    offers no Approve for the gate."""
    index = NAMES.index(name)
    gate = gates[index]
    for earlier in gates[:index]:
        if earlier["state"] != "approved":
            said = (
                f"{_label(gate)} of {company} cannot be approved before {_label(earlier)}, "
                f"which is {_state(earlier)}; nothing approved"
            )
            return gate_before(said, company)
    failing = [line["text"] for line in gate["checklist"] if not line["ok"]]
    if not failing:
        return None
    return (
        f"{_label(gate)} of {company} cannot be approved; its checklist fails: "
        f"{'; '.join(map(str, failing))}. Nothing approved"
    )


def approve_in(run: Run, ctx: Context, name: str) -> dict[str, Any]:
    """Record the user's approval of gate `name` (in the caller's transaction) and return the gate
    as judged with it: no gate reads `gate_approvals` but `_latest_approvals`, so its inputs and
    checklist are as they were. E802 when an earlier gate is not approved or its checklist
    fails."""
    gates = evaluate(ctx)
    index = NAMES.index(name)
    gate = gates[index]
    refusal = not_ready(gates, name, ctx.company)
    if refusal is not None:
        raise GateNotReady(refusal)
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
    lines = [(line["ok"], line["text"]) for line in gate["checklist"]]
    state, reason = _judge(row, None, gate["input_hashes"], gate["input_hash"], lines)
    return {**gate, "state": state, "reason": reason}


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
            "invoice_due_days": values.days(con, "invoice_due_days"),
            "gates": evaluate(ctx),
            "gates_off": None if ctx.enforced else gates_off(),
        }


def gate_states(run: Run, company: str) -> list[dict[str, str]]:
    """The open engagement's gates, in order, with their state only (`states`: inputs and
    checklists worked out only where the state depends on them). E803 when there is none."""
    with company_database(run, company) as con:
        found = states(context(con, run.root, company))
    return [{"gate": gate.name, "title": gate.title, "state": found[gate.name]} for gate in GATES]


ROUTINE = re.compile(
    r"has mapped figures for it$|^no (held|mapping items|figures|queries)|every ledger in both"
    r"|is mapped to an account$|is in a query|confirmed annual by the user$|parse ties"
)
"""The passing lines a gate's text only counts; any other says what was not checked."""


def _notable(text: str) -> bool:
    return NOT_AVAILABLE in text or not ROUTINE.search(text)


def format_gate(gate: dict[str, Any], *, full: bool = False) -> str:
    """The gate's state, its failing lines and what a pass left unchecked; how many pass."""
    lines = gate["checklist"]
    shown = [x for x in lines if full or not x["ok"] or _notable(x["text"])]
    passed = sum(1 for x in lines if x["ok"])
    out = [f"{gate['gate']} {gate['title']}: {_state(gate)}; {passed} of {len(lines)} checks pass"]
    out += [f"    {'pass' if x['ok'] else 'FAIL'}: {x['text']}" for x in shown]
    return "\n".join([*out, f"    unlocks: {gate['unlocks']}"])


def format_status(result: dict[str, Any], *, full: bool = False) -> str:
    head = f"{result['company']}: engagement #{result['engagement_id']}, gates in order"
    note = [result["gates_off"]] if result.get("gates_off") else []
    return "\n".join([head, *note, *(format_gate(gate, full=full) for gate in result["gates"])])

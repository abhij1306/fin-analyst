"""FDD findings (docs/product.md F8, table `fdd_findings` in db/schema/fdd_findings.sql).

Claude proposes a finding with evidence (`fin fdd finding propose`) and edits or drops it while it
is a draft; only the user marks it final (`fin fdd finding final`, a hook asks first) or returns a
final one to draft (`--undo`):

    draft -> final -> draft (undo), or draft -> dropped.

The amount is never typed: it comes from the linked evidence (an adjustment, whose revenue effect
is taken for a finding on revenue, a net debt item, a
reconciliation run, else a query; view `fdd_finding_rows`). The linked query's answer is the
management response. Making a finding final snapshots its amount, source, link status and response
(`_snapshot`); a final one shows the snapshot, and `flags` says when the live evidence changed
since, or when its link is rejected or withdrawn. Text has no typed number and no
valuation, investment-rating or buy/don't-buy language (E970). A finding of area forensic rests on
forensic flags (`--flags`, `fin.fdd.finding_flags`), evidence that gives no amount. `collect` is
what the report reads.
"""

from collections.abc import Callable
from typing import Any

import duckdb

from fin.audit.errors import FddFindingInvalid, FddFindingUnknown
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts, fetch_one
from fin.diligence.engagement import company_database, require_open, rupees
from fin.diligence.evidence import checked
from fin.fdd import finding_flags
from fin.report.lint import FDD_ALLOWED, JUDGING, phrase, typed_number_lines
from fin.wording import listed

AREAS = ("qoe", "working_capital", "net_debt", "revenue", "walkthroughs", "provisions", "tax",
         "contingencies", "related_parties", "inquiries", "forensic", "other")  # fmt: skip
IMPACTS = ("ebitda", "net_debt", "working_capital", "revenue", "disclosure", "none")
SEVERITIES = ("high", "medium", "low")
DEALS = ("price", "spa_protection", "condition_precedent", "further_work", "none")
TEXTS = ("title", "observation", "implication")
LINKS = {
    "adj_id": ("adjustments", "adj_id"),
    "netdebt_item_id": ("netdebt_items", "item_id"),
    "recon_id": ("recon_runs", "recon_id"),
    "query_id": ("accountant_queries", "query_id"),
}
AMOUNT_LINKS = ("adj_id", "netdebt_item_id", "recon_id")
CLASSES = ("inference", "open")
CHOICES = {"area": AREAS, "impact_type": IMPACTS, "severity": SEVERITIES,
           "deal_consideration": DEALS}  # fmt: skip
ORDER = "list_position(['high', 'medium', 'low'], severity), finding_id"


def _field_problems(fields: dict[str, Any]) -> list[str]:
    """Problems with the choice and text fields given."""
    problems = []
    for name, allowed in CHOICES.items():
        if name in fields and fields[name] not in allowed:
            problems.append(f"{name} {fields[name]!r} is not one of {', '.join(allowed)}")
    for name in ("title", "observation", "evidence"):
        if name in fields and not (fields[name] or "").strip():
            problems.append(f"give the {name}")
    for name in TEXTS:
        text = fields.get(name) or ""
        if typed_number_lines(text, FDD_ALLOWED):
            problems.append(f"the {name} has a typed number (amounts come from the evidence)")
        if JUDGING.search(text):
            problems.append(
                f"the {name} has valuation, rating or buy/don't-buy language "
                f"(matched: '{phrase(text)}')"
            )
    return problems


def _class_problems(fields: dict[str, Any]) -> list[str]:
    """A proposed evidence class (SPEC-22 item 1) only for a finding with no amount link and no
    query, and only inference or open: never confirmed; a linked finding takes its links' class."""
    cls = fields.get("evidence_class")
    if cls is None:
        return []
    if cls not in CLASSES:
        return [f"class {cls!r} is not one of {', '.join(CLASSES)} (never confirmed)"]
    if any(fields.get(name) is not None for name in LINKS):
        return ["a finding with an amount link or a query takes its class from them: no --class"]
    return []


def _check(
    con: duckdb.DuckDBPyConnection,
    engagement_id: int,
    fields: dict[str, Any],
    look_up: bool = True,
    current: Callable[[], dict[str, str]] | None = None,
) -> None:
    """E970 for any field at fault, every problem listed. `look_up`: check the forensic flags
    against the current runs (`fin.fdd.finding_flags`; only flags given now are)."""
    problems = _field_problems(fields)
    problems += finding_flags.problems(
        con,
        engagement_id,
        fields.get("area"),
        fields.get("flag_ids") or [],
        look_up=look_up,
        current=current,
    )
    if sum(fields.get(name) is not None for name in AMOUNT_LINKS) > 1:
        problems.append("link at most one of --adjustment, --netdebt-item, --recon")
    problems += _class_problems(fields)
    for name, (table, column) in LINKS.items():
        value = fields.get(name)
        if value is None:
            continue
        found = con.execute(
            f"SELECT count(*) FROM {table} WHERE {column} = ? AND engagement_id = ?",
            [value, engagement_id],
        ).fetchone()
        if not found or not found[0]:
            problems.append(f"{table} has no #{value} in the open engagement")
    if problems:
        raise FddFindingInvalid("; ".join(problems) + "; nothing stored")


def _checked_evidence(
    con: duckdb.DuckDBPyConnection, run: Run, engagement_id: int, values: dict[str, Any]
) -> dict[str, Any]:
    """The values with their typed evidence checked (`fin.diligence.evidence`). E970 for a
    reconciliation run that a later one replaced."""
    latest = con.execute(
        "SELECT max(n.recon_id) FROM recon_runs r JOIN recon_runs n USING (engagement_id, name, "
        "period) WHERE r.recon_id = ?",
        [values.get("recon_id")],
    ).fetchone()
    if latest and latest[0] is not None and latest[0] != values["recon_id"]:
        raise FddFindingInvalid(
            f"reconciliation run #{values['recon_id']} was run again since: link #{latest[0]}; "
            "nothing stored"
        )
    if not values.get("evidence"):
        return values
    return values | {"evidence": checked(con, run.root, engagement_id, values["evidence"])}


def _cleaned(fields: dict[str, Any]) -> dict[str, Any]:
    out = dict(fields)
    for name in (*TEXTS, "evidence"):
        if out.get(name):
            out[name] = " ".join(out[name].split())
    return out


def propose(run: Run, company: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Store a draft finding in the open engagement. E803 without one; E970 for a field at fault."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        engagement_id = engagement["engagement_id"]
        values = _cleaned(fields)
        current = finding_flags.current_hashes(con, run.root, company, engagement)
        _check(con, engagement_id, dict.fromkeys(LINKS) | values, current=current)
        values = _checked_evidence(con, run, engagement_id, values)
        columns = [*CHOICES, *TEXTS, "evidence", "evidence_class", *LINKS]
        now = utcnow()
        (finding_id,) = fetch_one(
            con,
            f"INSERT INTO fdd_findings (engagement_id, {', '.join(columns)}, status, "
            "created_run_id, created_at, status_run_id, status_at) VALUES "
            f"(?, {', '.join('?' for _ in columns)}, 'draft', ?, ?, ?, ?) RETURNING finding_id",
            [engagement_id, *(values.get(c) for c in columns), run.run_id, now, run.run_id, now],
        )
        finding_flags.store(con, finding_id, values.get("flag_ids") or [])
        _log(run, company, finding_id, f"proposed ({fields['severity']}, {fields['area']})")
        return _rows(con, engagement_id, [finding_id])[0]


def update(run: Run, company: str, finding_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    """Change a draft's fields; a link given replaces the amount link. E971 unless it is a draft."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        engagement_id = engagement["engagement_id"]
        row = _one(con, engagement_id, finding_id, "draft", "updated", company)
        if any(fields.get(name) is not None for name in AMOUNT_LINKS):
            fields = dict.fromkeys(AMOUNT_LINKS) | fields
        values = _cleaned(fields)
        flag_ids = values.pop("flag_ids", None)
        stored = {name: row[name] for name in (*LINKS, "area")} | {
            "flag_ids": row["flag_ids"] or []
        }
        given = values | ({"flag_ids": flag_ids} if flag_ids is not None else {})
        current = finding_flags.current_hashes(con, run.root, company, engagement)
        _check(con, engagement_id, stored | given, look_up=flag_ids is not None, current=current)
        values = _checked_evidence(con, run, engagement_id, values)
        if flag_ids is not None:
            finding_flags.store(con, finding_id, flag_ids)
        if values:
            sets = ", ".join(f"{name} = ?" for name in values)
            con.execute(
                f"UPDATE fdd_findings SET {sets}, status_run_id = ?, status_at = ? "
                "WHERE finding_id = ?",
                [*values.values(), run.run_id, utcnow(), finding_id],
            )
        _log(run, company, finding_id, "updated " + ", ".join(sorted(given)))
        return _rows(con, engagement_id, [finding_id])[0]


def set_status(run: Run, company: str, ids: list[int], status: str) -> list[dict[str, Any]]:
    """Move findings, all or nothing: draft -> dropped (Claude), draft -> final or final -> draft
    (the user's word only). E971 for an id not in the open engagement or in the wrong state."""
    before = {"dropped": "draft", "final": "draft", "draft": "final"}[status]
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        engagement_id = require_open(con, company)["engagement_id"]
        for finding_id in ids:
            _one(con, engagement_id, finding_id, before, f"made {status}", company)
        for finding_id in ids:
            con.execute(
                "UPDATE fdd_findings SET status = ?, status_run_id = ?, status_at = ? "
                "WHERE finding_id = ?",
                [status, run.run_id, utcnow(), finding_id],
            )
            _snapshot(con, finding_id, keep=status == "final")
            _log(run, company, finding_id, f"{before} -> {status}")
        return _rows(con, engagement_id, ids)


def _snapshot(con: duckdb.DuckDBPyConnection, finding_id: int, keep: bool) -> None:
    """Copy the live amount, source, link status and response into the final_* columns (what
    the user signed off), or clear them when the finding returns to draft."""
    if keep:
        con.execute(
            "UPDATE fdd_findings f SET final_amount = v.live_amount, "
            "final_amount_source = v.live_amount_source, final_link_status = v.link_status, "
            "final_response = v.live_response, final_response_source = v.live_response_source "
            "FROM fdd_finding_rows v WHERE v.finding_id = f.finding_id AND f.finding_id = ?",
            [finding_id],
        )
        return
    con.execute(
        "UPDATE fdd_findings SET final_amount = NULL, final_amount_source = NULL, "
        "final_link_status = NULL, final_response = NULL, final_response_source = NULL "
        "WHERE finding_id = ?",
        [finding_id],
    )


def _one(
    con: duckdb.DuckDBPyConnection,
    engagement_id: int,
    finding_id: int,
    state: str,
    what: str,
    company: str,
) -> dict[str, Any]:
    rows = _rows(con, engagement_id, [finding_id])
    if not rows or rows[0]["status"] != state:
        found = rows[0]["status"] if rows else "not in the open engagement"
        raise FddFindingUnknown(
            listed(
                f"FDD finding #{finding_id} cannot be {what} ({found}; it must be {state}); "
                "nothing changed",
                company,
                "fdd findings",
            )
        )
    return rows[0]


def _log(run: Run, company: str, finding_id: int, what: str) -> None:
    run.event(
        "fdd",
        f"FDD finding #{finding_id}: {what}",
        context={"company": company, "finding_id": finding_id},
    )


def _rows(
    con: duckdb.DuckDBPyConnection, engagement_id: int, ids: list[int] | None = None
) -> list[dict[str, Any]]:
    where = " AND list_contains(?::INTEGER[], finding_id)" if ids is not None else ""
    return fetch_dicts(
        con,
        f"SELECT * FROM fdd_finding_rows WHERE engagement_id = ?{where} ORDER BY {ORDER}",
        [engagement_id] + ([ids] if ids is not None else []),
    )


def collect(
    con: duckdb.DuckDBPyConnection, engagement_id: int, drafts: bool = False
) -> list[dict[str, Any]]:
    """The report's findings: final ones (and drafts with `drafts`), by severity then id,
    with amount, amount_source and management_response. Dropped ones never."""
    wanted = ("final", "draft") if drafts else ("final",)
    return [r for r in _rows(con, engagement_id) if r["status"] in wanted]


def list_findings(run: Run, company: str, every: bool = False) -> list[dict[str, Any]]:
    """The open engagement's findings; dropped ones only with `every`. E803 without one."""
    with company_database(run, company) as con:
        rows = _rows(con, require_open(con, company)["engagement_id"])
    return [r for r in rows if every or r["status"] != "dropped"]


def format_finding(row: dict[str, Any]) -> str:
    amount = (
        f"{rupees(row['amount'])} from {row['amount_source']}"
        if row["amount"] is not None
        else "no amount"
    )
    lines = [
        f"FDD finding #{row['finding_id']} [{row['status']}] {row['severity']} "
        f"{row['area']}: {row['title']}",
        f"  {row['observation']}",
        f"  impact {row['impact_type']}, {amount}; deal consideration {row['deal_consideration']}",
        f"  evidence: {row['evidence']}",
        f"  class: {row['class']} ({row['class_basis']})",
    ]
    if row.get("flag_ids"):
        lines.append(f"  forensic flags: {finding_flags.flag_text(row)} (`fin forensic flags`)")
    if row["implication"]:
        lines.insert(2, f"  implication: {row['implication']}")
    if row["query_id"] is not None:
        answer = row["management_response"] or _no_answer(row)
        lines.append(f"  management response (query #{row['query_id']}): {answer}")
    lines += [f"  FLAG: {flag}" for flag in flags(row)]
    return "\n".join(lines)


def _no_answer(row: dict[str, Any]) -> str:
    """No response: for a final finding, none when it was made final (its query may have been
    answered since, which `flags` says); else none yet, with the query's status."""
    if row["status"] == "final":
        return "no answer when made final"
    return f"no answer yet ({row['query_status']})"


def flags(row: dict[str, Any]) -> list[str]:
    """What the user should look at again: a final finding whose live evidence changed since it
    was made final (with the values now), and a link that was rejected or withdrawn."""
    out = []
    if row.get("changed_since_final"):
        now = (
            f"{rupees(row['live_amount'])} from {row['live_amount_source']}"
            if row["live_amount"] is not None
            else "no amount"
        )
        response = row["live_response"] or "no answer"
        out.append(f"changed since final: now {now}; management response now: {response}")
    if row.get("link_flag"):
        out.append(row["link_flag"])
    if gone := finding_flags.superseded(row):
        out.append(gone)
    return out

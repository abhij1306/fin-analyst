"""The review lifecycle every "map a list for the user to decide" table shares: ledgers to accounts,
customers to sectors, products to revenue classes, stock groups to inventory classes and trial
balance ledgers to tax classes.

Claude proposes a value for a row (`propose`: {<label>, <value>, confidence, reason}); nothing is
applied. The user confirms (`confirm`, optionally choosing another value) or rejects (`reject`)
the rows in review; fin never confirms one on its own. Every proposal and decision is appended to
the audit table `mapping_decisions` with the table's scope. What differs between the tables is
their `Spec` and the check of a value, which each table's module gives.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import duckdb

from fin.actor import CLAUDE, recorded
from fin.audit.errors import FinError
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.bank_mask import as_filed
from fin.diligence.engagement import company_database, refuse_if_closed
from fin.map.review import LOW_CONFIDENCE

Check = Callable[[Any, str], str]
Extra = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class Spec:
    """One mapping table: where its rows are, what a proposal names, and how it refuses.

    `fields`: the proposal's keys for the label and the value. `section`: the mapping_decisions
    section (None: the row's trial balance group). `source`: what a label must be, after "is not".
    `change`: the review options that change a confirmed row. `unknown` and `no_value`: the text
    for ids that do not exist and for a row with no value to confirm. `rejected`: the text when a
    rejected row may not be confirmed until it is proposed again (None: it may). `closed`: refuse
    with E803 when the latest engagement is closed. `candidates`: SQL listing the labels that may be
    proposed when the table has no row for them yet (None: the table's own rows). `flag`: a yes/no
    column every proposal also gives and a confirmation may change. `stored`: the columns that
    hold a value (None: the value column alone); `select` then reads them back as the value."""

    table: str
    id_col: str
    label_col: str
    value_col: str
    fields: tuple[str, str]
    noun: str
    section: str | None
    scope: str
    error: type[FinError]
    source: str
    change: str
    unknown: Callable[[str], str]
    no_value: Callable[[int], str]
    rejected: Callable[[int], str] | None = None
    closed: bool = False
    reason_needed: bool = False
    candidates: str | None = None
    flag: str | None = None
    select: str = ""
    propose_clears: tuple[str, ...] = ()
    reject_clears: tuple[str, ...] | None = None
    stored: Callable[[str], dict[str, Any]] | None = None

    @property
    def query(self) -> str:
        return self.select or f"SELECT * FROM {self.table}"


def _columns(spec: Spec, value: Any) -> dict[str, Any]:
    return spec.stored(value) if spec.stored else {spec.value_col: value}


def _decided(spec: Spec, row: dict[str, Any]) -> str | None:
    value = row[spec.value_col]
    if spec.flag is None or row.get(spec.flag) is None:
        return value
    return f"{value}, {'' if row[spec.flag] else 'not '}{spec.flag}"


def decide(
    run: Run, company: str, spec: Spec, row: dict[str, Any], decision: str, actor: str
) -> None:
    """Append one mapping_decisions row for `row`."""
    actor, on_request = recorded(actor, decision)
    run.record(
        "mapping_decisions",
        {
            "company": company,
            "statement": row.get("statement"),
            "section": spec.section if spec.section is not None else row["group_name"] or "",
            "raw_label": row[spec.label_col],
            "account": _decided(spec, row),
            "scope": spec.scope,
            "decision": decision,
            "actor": actor,
            "on_request": on_request,
            "confidence": row["confidence"],
            "reason": row["reason"],
        },
    )


def _known(con: duckdb.DuckDBPyConnection, spec: Spec) -> dict[str, dict[str, Any] | None]:
    rows = {row[spec.label_col]: row for row in fetch_dicts(con, spec.query)}
    if spec.candidates is None:
        return dict(rows)
    return {label: rows.get(label) for (label,) in con.execute(spec.candidates).fetchall()}


def _confidence(spec: Spec, what: str, confidence: Any) -> float:
    if isinstance(confidence, bool) or not isinstance(confidence, int | float):
        raise spec.error(f"{what}: confidence must be a number from 0 to 1")
    if not 0 <= confidence <= 1:
        raise spec.error(f"{what}: confidence must be from 0 to 1")
    return float(confidence)


def _checked(
    spec: Spec, number: int, proposal: Any, known: dict[str, dict[str, Any] | None], check: Check
) -> str:
    """The value a proposal stores. E-code of the table for anything else."""
    what = f"proposal {number}"
    label_field, value_field = spec.fields
    if not isinstance(proposal, dict):
        names = ", ".join((*spec.fields, "confidence", "reason"))
        raise spec.error(f"{what}: expected an object with {names}")
    for field in (*spec.fields, "confidence", "reason"):
        if field not in proposal:
            raise spec.error(f"{what}: missing {field!r}")
    reason = proposal["reason"]
    if spec.reason_needed and (not isinstance(reason, str) or not reason.strip()):
        raise spec.error(f"{what}: 'reason' must say why, as text")
    if not isinstance(reason, str):
        raise spec.error(f"{what}: 'reason' must be text")
    if spec.flag is not None and not isinstance(proposal.get(spec.flag), bool):
        raise spec.error(f"{what}: {spec.flag!r} must be true or false")
    _confidence(spec, what, proposal["confidence"])
    value = check(proposal[value_field], what)
    label = proposal[label_field]
    if not isinstance(label, str) or label not in known:
        raise spec.error(f"{what}: {str(label)[:60]!r} is not {spec.source}")
    row = known[label]
    if row is not None and row["status"] == "confirmed":
        raise spec.error(
            f"{what}: {label!r} is confirmed as {row[spec.value_col]}; only the user changes it "
            f"(`fin review confirm <company> <id> {spec.change}`)"
        )
    return value


def _store(
    run: Run, con: duckdb.DuckDBPyConnection, spec: Spec, row: dict[str, Any] | None, values: list
) -> int:
    """Write one proposal (`values`: label, value, confidence, reason); returns the row's id."""
    label, *rest = values
    if row is None:
        sql = (
            f"INSERT INTO {spec.table} ({spec.label_col}, status, {spec.value_col}, confidence, "
            "reason, run_id, changed_at) VALUES (?, 'proposed', ?, ?, ?, ?, ?) "
            f"RETURNING {spec.id_col}"
        )
        return con.execute(sql, [label, *rest, run.run_id, utcnow()]).fetchall()[0][0]
    value, *rest = rest
    columns = _columns(spec, value)
    sets = "".join(f"{column} = ?, " for column in columns)
    sets += "".join(f"{column} = NULL, " for column in spec.propose_clears)
    con.execute(
        f"UPDATE {spec.table} SET status = 'proposed', {sets}confidence = ?, "
        f"reason = ?, run_id = ?, changed_at = ? WHERE {spec.id_col} = ?",
        [*columns.values(), *rest, run.run_id, utcnow(), row[spec.id_col]],
    )
    return row[spec.id_col]


def propose(
    run: Run,
    company: str,
    spec: Spec,
    proposals: list[Any],
    check: Check,
    noted: Extra | None = None,
) -> int:
    """Store Claude's proposals; nothing is confirmed. All or nothing: a bad proposal, or a label
    proposed twice in the batch, stores none. `noted`: what the mapping_decisions row also records
    for a value. Returns how many were stored; a low confidence is a warning (E302)."""
    with company_database(run, company, write=True) as con, transaction(con):
        proposals = as_filed(con, proposals)
        known = _known(con, spec)
        values, seen = [], set()
        for number, proposal in enumerate(proposals, start=1):
            values.append(_checked(spec, number, proposal, known, check))
            label = proposal[spec.fields[0]]
            if label in seen:
                raise spec.error(f"proposal {number}: {label[:60]!r} is proposed twice")
            seen.add(label)
        for proposal, value in zip(proposals, values, strict=True):
            label = proposal[spec.fields[0]]
            stored = [label, value, float(proposal["confidence"]), proposal["reason"]]
            row_id = _store(run, con, spec, known[label], stored)
            row = dict(known[label] or {})
            row.update(
                zip((spec.label_col, spec.value_col, "confidence", "reason"), stored, strict=True)
            )
            row.update(noted(value) if noted else {})
            if spec.flag is not None:
                row[spec.flag] = proposal[spec.flag]
                con.execute(
                    f"UPDATE {spec.table} SET {spec.flag} = ? WHERE {spec.id_col} = ?",
                    [row[spec.flag], row_id],
                )
            decide(run, company, spec, row, "proposed", CLAUDE)
            if row["confidence"] < LOW_CONFIDENCE:
                run.event(
                    "map",
                    f"{spec.noun} {label!r} proposed as {value} with confidence "
                    f"{row['confidence']}: low, review it",
                    level="warning",
                    code="E302",
                    context={"company": company, spec.id_col: row_id},
                )
    return len(proposals)


def rows(con: duckdb.DuckDBPyConnection, spec: Spec, ids: list[int]) -> list[dict[str, Any]]:
    """The rows with these ids, in the order given. The table's error for an unknown id."""
    found = {
        row[spec.id_col]: row
        for row in fetch_dicts(
            con, f"{spec.query} WHERE list_contains(?::INTEGER[], {spec.id_col})", [ids]
        )
    }
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise spec.error(spec.unknown(", ".join(missing))).with_context(ids=",".join(missing))
    return [found[i] for i in ids]


def _chosen(spec: Spec, row: dict[str, Any], chosen: str | None, check: Check) -> str:
    row_id = row[spec.id_col]
    if spec.rejected is not None and row["status"] == "rejected":
        context = {spec.id_col: row_id, "status": row["status"]}
        raise spec.error(spec.rejected(row_id)).with_context(**context)
    value = chosen if chosen is not None else row[spec.value_col]
    if value is None:
        raise spec.error(spec.no_value(row_id))
    return check(value, f"{spec.noun} #{row_id}")


def confirm(
    run: Run,
    company: str,
    spec: Spec,
    ids: list[int],
    chosen: str | None,
    *,
    actor: str,
    check: Check,
    extra: Extra | None = None,
) -> list[dict[str, Any]]:
    """Confirm the rows' proposed values (or `chosen` instead), all or nothing: the table's error
    for an unknown id, a value `check` refuses or a row with no value; E803 for a closed engagement
    when the table says so. `extra`: the other columns a confirmed value sets."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        if spec.closed:
            refuse_if_closed(con, company)
        found = rows(con, spec, ids)
        picked = [_chosen(spec, row, chosen, check) for row in found]
        for row, value in zip(found, picked, strict=True):
            columns = {spec.value_col: value, **(extra(value) if extra else {})}
            edited = value != row[spec.value_col] or (
                spec.flag in columns and columns[spec.flag] != row[spec.flag]
            )
            row.update(columns)
            columns = {**columns, **_columns(spec, value)}
            sets = "".join(f"{column} = ?, " for column in columns)
            con.execute(
                f"UPDATE {spec.table} SET status = 'confirmed', {sets}run_id = ?, changed_at = ? "
                f"WHERE {spec.id_col} = ?",
                [*columns.values(), run.run_id, utcnow(), row[spec.id_col]],
            )
            decide(run, company, spec, row, "edited" if edited else "confirmed", actor)
        return rows(con, spec, ids)


def reject(
    run: Run, company: str, spec: Spec, ids: list[int], *, actor: str
) -> list[dict[str, Any]]:
    """Reject the rows' proposals, all or nothing (the table's error for an unknown id; E803 for a
    closed engagement when the table says so). A rejected row is unmapped until a new proposal is
    confirmed."""
    ids = list(dict.fromkeys(ids))
    clears = spec.reject_clears if spec.reject_clears is not None else (spec.value_col,)
    cleared = "".join(f"{column} = NULL, " for column in clears)
    with company_database(run, company, write=True) as con, transaction(con):
        if spec.closed:
            refuse_if_closed(con, company)
        for row in rows(con, spec, ids):
            con.execute(
                f"UPDATE {spec.table} SET status = 'rejected', {cleared}run_id = ?, "
                f"changed_at = ? WHERE {spec.id_col} = ?",
                [run.run_id, utcnow(), row[spec.id_col]],
            )
            decide(run, company, spec, row, "rejected", actor)
        return rows(con, spec, ids)

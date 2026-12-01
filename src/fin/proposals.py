"""What every proposed-then-confirmed item shares (SPEC-23 rows 3 and 5: saved metrics and saved
checks): the name rule, the two decisions, the withdrawal and the fields each records.

The agent proposes an item (status `proposed`, with its actor and run); only the user confirms or
rejects it (docs/product.md, "Who acted"), and only the user withdraws a confirmed one (`withdrawn`:
no longer used). A rejected or withdrawn item stays with its run and its name stays used, so one
name always means one text in the audit trail.
"""

import re
from datetime import datetime
from typing import Any

from fin.actor import recorded
from fin.audit.errors import FinError
from fin.db.conn import utcnow

NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
TARGETS = ("confirmed", "rejected")


def status_sql(table: str, key: str) -> str:
    """The UPDATE that records a decision on one row of `table` (by `key`), with the values of
    `decision` in order and the key last."""
    marks = "status = ?, actor = ?, on_request = ?, decided_run_id = ?, decided_at = ?"
    return f"UPDATE {table} SET {marks} WHERE {key} = ?"  # noqa: S608


def decision(
    row: dict[str, Any],
    name: str,
    target: str,
    actor: str,
    run_id: str,
    *,
    what: str,
    refused: type[FinError],
) -> dict[str, Any]:
    """The fields a decision on the proposed `row` records (status, actor, on_request,
    decided_run_id, decided_at). `refused` (the item's status error) when `target` is not a
    decision or the row is not proposed."""
    if target not in TARGETS:
        raise refused(f"a {what} is confirmed or rejected, not {target!r}")
    if row["status"] != "proposed":
        raise refused(f"{name} is {row['status']}; only a proposed {what} is confirmed or rejected")
    who, on_request = recorded(actor, target)
    decided_at: datetime = utcnow()
    return {"status": target, "actor": who, "on_request": on_request, "decided_run_id": run_id,
            "decided_at": decided_at}  # fmt: skip


def withdrawal(
    row: dict[str, Any], name: str, actor: str, run_id: str, *, what: str, refused: type[FinError]
) -> dict[str, Any]:
    """The fields withdrawing the confirmed `row` records (status `withdrawn`, who and when).
    `refused` when the row is not confirmed."""
    if row["status"] != "confirmed":
        raise refused(f"{name} is {row['status']}; only a confirmed {what} is withdrawn")
    who, on_request = recorded(actor, "withdrawn")
    return {"status": "withdrawn", "actor": who, "on_request": on_request,
            "decided_run_id": run_id, "decided_at": utcnow()}  # fmt: skip


def values(decided: dict[str, Any], name: str) -> list[Any]:
    """The parameters of `status_sql` for a decision."""
    keys = ("status", "actor", "on_request", "decided_run_id", "decided_at")
    return [*(decided[k] for k in keys), name]

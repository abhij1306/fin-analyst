"""The one lifecycle of every item the agent proposes and the user decides (SPEC-23 principle 2;
docs/product.md, "Stored decisions"): playbook entries (`fin.playbook`), saved metrics
(`fin.metrics.saved`), saved checks (`fin.checks`), column profiles (`fin.services.profiles`),
measures (`fin.figures.measures`) and the data folder's templates (`fin.data_templates`).

- Statuses: `proposed`, `confirmed`, `rejected`, `withdrawn`. The agent proposes (its actor and
  run); only the user confirms or rejects a proposed item and withdraws a confirmed one
  (`fin.decisions` lists the commands). A playbook entry or a template the user states
  themselves is `added`: confirmed in one step.
- Only a confirmed item is used. A rejected or withdrawn item stays with its run and its name
  stays used, so one name always means one text in the audit trail.
- Every change backs up the file it changes (`fin.query.write.backup`) and appends one
  `item_changes` row to shared/audit.duckdb: the store, the company (None: every company), the
  item, the action, who and why (on_request), the item as JSON, and for a file its hash.
"""

import json
import re
from pathlib import Path
from typing import Any

from fin.actor import is_ai, recorded
from fin.audit.errors import FinError
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.paths import backups_dir
from fin.query.write import backup

NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
STATUSES = ("proposed", "confirmed", "rejected", "withdrawn")
FROM = {"confirmed": "proposed", "rejected": "proposed", "withdrawn": "confirmed"}
VERBS = {"confirm": "confirmed", "reject": "rejected", "withdraw": "withdrawn"}
VERB = {target: verb for verb, target in VERBS.items()}
STORES = ("playbook", "metric", "check", "profile", "measure", "template")
_DECIDED = ("status", "actor", "on_request", "decided_run_id", "decided_at")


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
    """The fields moving `row` to `target` records (status, actor, on_request, decided_run_id,
    decided_at): a proposed item is confirmed or rejected, a confirmed one withdrawn. `refused`
    (the store's own error) for any other move."""
    before = FROM.get(target)
    if before is None:
        raise refused(f"a {what} is confirmed, rejected or withdrawn, not {target!r}")
    if row["status"] != before:
        raise refused(f"{name} is {row['status']}; only a {before} {what} is {target}")
    who, on_request = recorded(actor, target)
    return dict(zip(_DECIDED, (target, who, on_request, run_id, utcnow()), strict=True))


def changed(
    run: Run,
    store: str,
    item: str,
    action: str,
    actor: str,
    detail: dict[str, Any],
    *,
    company: str | None,
    sha256: str | None = None,
    backup_path: str | None = None,
) -> None:
    """Append the change to `item_changes` (the item as JSON). An AI that changes an item does it
    because the user asked, except a proposal."""
    run.record(
        "item_changes",
        {"store": store, "company": company, "item": item, "action": action, "actor": actor,
         "on_request": action != "proposed" and is_ai(actor),
         "detail": json.dumps(detail, default=str, ensure_ascii=False),
         "sha256": sha256, "backup_path": backup_path},
    )  # fmt: skip


def backed_up(run: Run, path: Path) -> str | None:
    """Back up `path` (once per run) when it exists; its place under the data folder, or None."""
    if not path.is_file():
        return None
    target = backups_dir(run.root) / run.run_id / path.relative_to(run.root)
    if not target.is_file():
        backup(run.root, path, run)
    return target.relative_to(run.root).as_posix()


def store_decision(
    run: Run,
    path: Path,
    table: str,
    key: str,
    row: dict[str, Any],
    decided: dict[str, Any],
    *,
    store: str,
    company: str | None,
) -> None:
    """Record a decision on the row of `table` in the database at `path` whose `key` is
    row[key]: back the database up, update the row while it still has its old status, and append
    the change. The caller checked the move with `decision`."""
    copy = backed_up(run, path)
    marks = ", ".join(f"{k} = ?" for k in _DECIDED)
    sql = f"UPDATE {table} SET {marks} WHERE {key} = ? AND status = ?"  # noqa: S608
    with connect(path, write=True) as con:
        con.execute(sql, [*(decided[k] for k in _DECIDED), row[key], row["status"]])
    name = str(row.get("name") or row.get(key))
    after = {k: v for k, v in row.items() if k != "preview"} | decided
    changed(run, store, name, decided["status"], decided["actor"], after, company=company,
            backup_path=copy)  # fmt: skip

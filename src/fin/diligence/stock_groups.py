"""Stock groups to inventory classes (SPEC-23 row 7; `fin map stock`, `fin review ... --stock`), as
ledgers are mapped to accounts.

A stock summary load adds its stock groups (as filed) to `stock_groups` (db/schema/operating.sql)
as pending (`sync`). Claude proposes an inventory class for each (`propose`): an account of the
dictionary whose parent is `inventories` (the Schedule III classes fin seeds, and any the user
added), never a list in the code. The user confirms (`confirm`, `--class` to choose another) or
rejects (`reject`) them in review; only a confirmed group has a class in stock_current and
stock_by_class, the others are `unmapped`, never guessed.

Every proposal and decision is appended to the audit table `mapping_decisions` (scope 'stock').
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.actor import CLAUDE, recorded
from fin.audit.errors import StockGroupInvalid
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database
from fin.paths import dictionary_db_path

PARENT = "inventories"


def classes(root: Path) -> list[str]:
    """The inventory classes: the dictionary accounts under `inventories`."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    with connect(path) as con:
        sql = "SELECT account FROM accounts WHERE parent = ? ORDER BY account"
        return [account for (account,) in con.execute(sql, [PARENT]).fetchall()]


def sync(con: duckdb.DuckDBPyConnection, run_id: str) -> int:
    """Add the groups of the loaded stock summaries not in `stock_groups` yet, as pending."""
    added = con.execute(
        "INSERT INTO stock_groups (stock_group, status, run_id, changed_at) SELECT l.stock_group, "
        "'pending', ?, ? FROM stock_lines l JOIN source_files s ON s.file_id = l.file_id "
        "WHERE s.status = 'loaded' AND s.kind = 'stock' "
        "AND l.stock_group NOT IN (SELECT stock_group FROM stock_groups) "
        'GROUP BY l.stock_group ORDER BY min(l.file_id), min(l."row") RETURNING stock_group_id',
        [run_id, utcnow()],
    ).fetchall()
    return len(added)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The groups (only those waiting for a decision when `open_only`), by id, with their items
    and closing value in the loaded summaries."""
    return fetch_dicts(
        con,
        "SELECT g.*, count(l.item) AS items, sum(l.closing_value) AS closing_value "
        "FROM stock_groups g LEFT JOIN (SELECT x.* FROM stock_lines x JOIN source_files s "
        "ON s.file_id = x.file_id AND s.status = 'loaded') l ON l.stock_group = g.stock_group "
        "WHERE NOT ? OR g.status IN ('pending', 'proposed') GROUP BY ALL ORDER BY g.stock_group_id",
        [open_only],
    )


def list_groups(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


def _decide(run: Run, company: str, row: dict[str, Any], decision: str, actor: str) -> None:
    actor, on_request = recorded(actor, decision)
    run.record(
        "mapping_decisions",
        {"company": company, "statement": None, "section": "stock group",
         "raw_label": row["stock_group"], "account": row["account"], "scope": "stock",
         "decision": decision, "actor": actor, "on_request": on_request,
         "confidence": row["confidence"], "reason": row["reason"]},
    )  # fmt: skip


def check_class(value: Any, what: str, known: list[str]) -> str:
    """The class as stored. E885 for anything but an account under inventories."""
    if not isinstance(value, str) or value.strip() not in known:
        raise StockGroupInvalid(
            f"{what}: the class must be an account under inventories ({', '.join(known)})"
        ).with_context(value=str(value)[:40])
    return value.strip()


def _check(number: int, proposal: Any, known: dict[str, Any], names: list[str]) -> None:
    what = f"proposal {number}"
    if not isinstance(proposal, dict) or not {
        "stock_group",
        "class",
        "confidence",
        "reason",
    } <= set(proposal):
        raise StockGroupInvalid(
            f"{what}: expected an object with stock_group, class, confidence, reason"
        )
    confidence = proposal["confidence"]
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, int | float)
        or not 0 <= confidence <= 1
    ):
        raise StockGroupInvalid(f"{what}: confidence must be a number from 0 to 1")
    if not isinstance(proposal["reason"], str) or not proposal["reason"].strip():
        raise StockGroupInvalid(f"{what}: 'reason' must say why, as text")
    check_class(proposal["class"], what, names)
    row = known.get(proposal["stock_group"]) if isinstance(proposal["stock_group"], str) else None
    if row is None:
        raise StockGroupInvalid(
            f"{what}: {str(proposal['stock_group'])[:60]!r} is not a group of a loaded stock "
            "summary (`fin map stock <company>` lists them as filed)"
        )
    if row["status"] == "confirmed":
        raise StockGroupInvalid(
            f"{what}: {row['stock_group']!r} is confirmed as {row['account']}; only the user "
            "changes it (`fin review confirm <company> <id> --stock --class <class>`)"
        )


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({stock_group, class, confidence, reason}); nothing is confirmed.
    All or nothing: a bad proposal (E885) stores none."""
    names = classes(run.root)
    with company_database(run, company, write=True) as con, transaction(con):
        known = {r["stock_group"]: r for r in fetch_dicts(con, "SELECT * FROM stock_groups")}
        seen: set[str] = set()
        for number, proposal in enumerate(proposals, start=1):
            _check(number, proposal, known, names)
            if proposal["stock_group"] in seen:
                raise StockGroupInvalid(
                    f"proposal {number}: {proposal['stock_group'][:60]!r} is proposed twice"
                )
            seen.add(proposal["stock_group"])
        for proposal in proposals:
            row = known[proposal["stock_group"]]
            row.update(
                status="proposed",
                account=proposal["class"].strip(),
                confidence=float(proposal["confidence"]),
                reason=proposal["reason"],
            )
            con.execute(
                "UPDATE stock_groups SET status = 'proposed', account = ?, confidence = ?, "
                "reason = ?, run_id = ?, changed_at = ? WHERE stock_group_id = ?",
                [row["account"], row["confidence"], row["reason"], run.run_id, utcnow(),
                 row["stock_group_id"]],
            )  # fmt: skip
            _decide(run, company, row, "proposed", CLAUDE)
    return len(proposals)


def _rows(con: duckdb.DuckDBPyConnection, ids: list[int]) -> list[dict[str, Any]]:
    found = {
        r["stock_group_id"]: r
        for r in fetch_dicts(
            con,
            "SELECT * FROM stock_groups WHERE list_contains(?::INTEGER[], stock_group_id)",
            [ids],
        )
    }
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise StockGroupInvalid(f"no stock group with id {', '.join(missing)} (`fin map stock`)")
    return [found[i] for i in ids]


def confirm(
    run: Run, company: str, ids: list[int], chosen: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the groups' proposed classes (or `chosen` instead), all or nothing. E885 for an
    unknown id, a class that is not under inventories, or a group with no class proposed or
    given."""
    ids, names = list(dict.fromkeys(ids)), classes(run.root)
    with company_database(run, company, write=True) as con, transaction(con):
        rows = _rows(con, ids)
        picked = {}
        for row in rows:
            what = f"stock group #{row['stock_group_id']}"
            value = chosen if chosen is not None else row["account"]
            if value is None:
                raise StockGroupInvalid(f"{what} has no proposed class; give one with --class")
            picked[row["stock_group_id"]] = check_class(value, what, names)
        for row in rows:
            value = picked[row["stock_group_id"]]
            edited = value != row["account"]
            row["account"] = value
            con.execute(
                "UPDATE stock_groups SET status = 'confirmed', account = ?, run_id = ?, "
                "changed_at = ? WHERE stock_group_id = ?",
                [value, run.run_id, utcnow(), row["stock_group_id"]],
            )
            _decide(run, company, row, "edited" if edited else "confirmed", actor)
        return _rows(con, ids)


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the groups' proposals, all or nothing (E885 for an unknown id)."""
    ids = list(dict.fromkeys(ids))
    with company_database(run, company, write=True) as con, transaction(con):
        rows = _rows(con, ids)
        for row in rows:
            con.execute(
                "UPDATE stock_groups SET status = 'rejected', account = NULL, run_id = ?, "
                "changed_at = ? WHERE stock_group_id = ?",
                [run.run_id, utcnow(), row["stock_group_id"]],
            )
            _decide(run, company, row, "rejected", actor)
        return _rows(con, ids)


def format_group(row: dict[str, Any]) -> str:
    line = f"stock group #{row['stock_group_id']} [{row['status']}] {row['stock_group']!r}"
    line += f": {row.get('items', 0)} items"
    if row["account"]:
        line += f" -> {row['account']}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

"""Stock groups to inventory classes (SPEC-23 row 7; `fin map stock`, `fin review ... --stock`), as
ledgers are mapped to accounts.

A stock summary load adds its stock groups (as filed) to `stock_groups` (db/schema/operating.sql)
as pending (`sync`). Claude proposes an inventory class for each (`propose`): an account of the
dictionary whose parent is `inventories` (the Schedule III classes fin seeds, and any the user
added), never a list in the code. The user confirms (`confirm`, `--class` to choose another) or
rejects (`reject`) them in review (`fin.diligence.mapping_table`, scope 'stock'); only a confirmed
group has a class in stock_current and stock_by_class, the others are `unmapped`, never guessed.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import StockGroupInvalid
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence import mapping_table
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


def check_class(value: Any, what: str, known: list[str]) -> str:
    """The class as stored. E885 for anything but an account under inventories."""
    if not isinstance(value, str) or value.strip() not in known:
        raise StockGroupInvalid(
            f"{what}: the class must be an account under inventories ({', '.join(known)})"
        ).with_context(value=str(value)[:40])
    return value.strip()


SPEC = mapping_table.Spec(
    table="stock_groups",
    id_col="stock_group_id",
    label_col="stock_group",
    value_col="account",
    fields=("stock_group", "class"),
    noun="stock group",
    section="stock group",
    scope="stock",
    error=StockGroupInvalid,
    source=("a group of a loaded stock summary (`fin map stock <company>` lists them as filed)"),
    change="--stock --class <class>",
    unknown=lambda ids: f"no stock group with id {ids} (`fin map stock`)",
    no_value=lambda i: f"stock group #{i} has no proposed class; give one with --class",
    reason_needed=True,
    unique=True,
)


def _checker(root: Path) -> mapping_table.Check:
    known = classes(root)
    return lambda value, what: check_class(value, what, known)


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({stock_group, class, confidence, reason}); nothing is confirmed.
    All or nothing: a bad proposal (E885) stores none."""
    return mapping_table.propose(run, company, SPEC, proposals, _checker(run.root))


def confirm(
    run: Run, company: str, ids: list[int], chosen: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the groups' proposed classes (or `chosen` instead), all or nothing. E885 for an
    unknown id, a class that is not under inventories, or a group with no class proposed or
    given."""
    check = _checker(run.root)
    return mapping_table.confirm(run, company, SPEC, ids, chosen, actor=actor, check=check)


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the groups' proposals, all or nothing (E885 for an unknown id)."""
    return mapping_table.reject(run, company, SPEC, ids, actor=actor)


def format_group(row: dict[str, Any]) -> str:
    line = f"stock group #{row['stock_group_id']} [{row['status']}] {row['stock_group']!r}"
    line += f": {row.get('items', 0)} items"
    if row["account"]:
        line += f" -> {row['account']}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

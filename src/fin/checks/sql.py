"""Running a saved check's SQL (SPEC-23 row 5; docs/forensic.md, "Saved checks").

Each SELECT goes through the `fin sql` guard (`fin.query.run.check_select`: one SELECT, and E810
for SQL naming `mask_values`) and runs on the connection the command already holds, closed to
every file outside the database first (`fin.db.conn.lock_files`). A flag check's rows become
flags; a compare check's two SELECTs become reconciliation lines keyed by period and key. Nothing
here writes.

A flag row needs `period` and `description`, and `source` (text) or `file_id` (with
`sheet` and `row`, or `page`); `amount`, `ledger`, `account`, `party`,
`voucher_type`, `voucher_no` and `entry_date` are taken when present. A compare side needs
`period`, the key column and `amount`; `source` is taken when present. An amount is exact
(DECIMAL or an integer, at most two decimals): a DOUBLE is refused, never rounded.
"""

import json
from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.errors import ReadOnlyViolation, SavedCheckInvalid, SqlFailed
from fin.db.conn import lock_files
from fin.query.run import check_select
from fin.reconcile.base import kind_of, make_line

FLAG_NEEDS = ("period", "description")
SOURCE_ANY = ("source", "file_id")
FLAG_TAKES = ("ledger", "account", "party", "voucher_type", "voucher_no", "entry_date")
LEVEL = "check"
SHOWN = 20
CENTS = Decimal("0.01")
Lines = dict[str, list[dict[str, Any]]]


def select(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    """(columns, rows) of one check SELECT on `con`. E810 when it names mask_values; E720 when it is
    not one SELECT statement or fails."""
    try:
        check_select(con, sql)
    except (ReadOnlyViolation, SqlFailed) as exc:
        raise SavedCheckInvalid(
            f"a check is one read-only SELECT statement (WITH ... SELECT counts): {exc.message}"
        ) from exc
    lock_files(con)
    try:
        cursor = con.execute(sql)
        columns = [str(column[0]) for column in cursor.description or []]
        return columns, cursor.fetchall()
    except duckdb.Error as exc:
        cause = " ".join(str(exc).split())
        raise SavedCheckInvalid(f"the check's SELECT failed: {cause}") from exc


def _amount(value: Any, where: str) -> Decimal | None:
    """An exact amount, or None. E720 for a DOUBLE, text or more than two decimals."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        raise SavedCheckInvalid(
            f"{where}: amount {value!r} is not exact; cast it to DECIMAL(20, 2)"
        )
    amount = Decimal(value)
    if amount != amount.quantize(CENTS):
        raise SavedCheckInvalid(f"{where}: amount {amount} has more than two decimals")
    return amount.quantize(CENTS)


def _missing(columns: list[str], needs: tuple[str, ...]) -> list[str]:
    return [c for c in needs if c not in columns]


def _refuse_missing(what: str, missing: list[str], columns: list[str]) -> None:
    if missing:
        raise SavedCheckInvalid(
            f"{what} returns no {', '.join(missing)} column (its columns: "
            f"{', '.join(columns) or 'none'})"
        )


def _file_names(con: duckdb.DuckDBPyConnection) -> dict[int, str]:
    return dict(con.execute("SELECT file_id, file_name FROM source_files").fetchall())


def _source(row: dict[str, Any], files: dict[int, str], where: str) -> str:
    """The row's `source`, else its file, sheet!row or page."""
    if row.get("source"):
        return str(row["source"])
    file_id = row.get("file_id")
    if file_id is None or file_id not in files:
        raise SavedCheckInvalid(f"{where}: no source and no file_id of a loaded file")
    if row.get("sheet") and row.get("row") is not None:
        return f"{files[file_id]} {row['sheet']}!{row['row']}"
    if row.get("page") is not None:
        return f"{files[file_id]} page {row['page']}"
    return files[file_id]


def _flag(row: dict[str, Any], files: dict[int, str], where: str) -> dict[str, Any]:
    if row["period"] is None or not str(row["description"] or "").strip():
        raise SavedCheckInvalid(f"{where}: period and description are needed on every row")
    amount = _amount(row.get("amount"), where)
    if amount == 0:
        raise SavedCheckInvalid(f"{where}: amount 0; return NULL for a row with no amount")
    if row.get("entry_date") is not None and not isinstance(row["entry_date"], date):
        raise SavedCheckInvalid(f"{where}: entry_date {row['entry_date']!r} is not a DATE")
    return {
        "period": str(row["period"]),
        "description": str(row["description"]).strip(),
        "amount": amount,
        "source": _source(row, files, where),
        "file_id": row.get("file_id"),
        "sheet": row.get("sheet"),
        "row": row.get("row"),
        "page": row.get("page"),
        **{key: row.get(key) for key in FLAG_TAKES},
    }


def flag_rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[dict[str, Any]]:
    """The flagged rows of a flag check. E720 when a column it needs is missing or a row is not
    usable (the message names the row)."""
    columns, rows = select(con, sql)
    missing = _missing(columns, FLAG_NEEDS)
    if not any(c in columns for c in SOURCE_ANY):
        missing.append("source (or file_id)")
    _refuse_missing("the flag check's SELECT", missing, columns)
    files = _file_names(con) if "file_id" in columns else {}
    return [
        _flag(dict(zip(columns, values, strict=True)), files, f"row {n}")
        for n, values in enumerate(rows, 1)
    ]


def _side(
    con: duckdb.DuckDBPyConnection, sql: str, key: str, side: str
) -> dict[tuple[str, str], tuple[Decimal | None, str | None]]:
    columns, rows = select(con, sql)
    _refuse_missing(f"the {side} SELECT", _missing(columns, ("period", key, "amount")), columns)
    out: dict[tuple[str, str], tuple[Decimal | None, str | None]] = {}
    for n, values in enumerate(rows, 1):
        row = dict(zip(columns, values, strict=True))
        where = f"{side} row {n}"
        if row["period"] is None or row[key] is None:
            raise SavedCheckInvalid(f"{where}: period and {key} are needed on every row")
        at = (str(row["period"]), str(row[key]))
        if at in out:
            raise SavedCheckInvalid(
                f"{where}: {key} {at[1]} repeats in {at[0]}; the {side} SELECT gives one row "
                f"per period and {key} (GROUP BY them)"
            )
        source = row.get("source")
        out[at] = (_amount(row["amount"], where), None if source is None else str(source))
    return out


def compare_lines(con: duckdb.DuckDBPyConnection, check: dict[str, Any]) -> Lines:
    """period -> the reconciliation lines of a compare check: one per key on either side. A line
    whose two amounts differ by no more than the tolerance is matched (its difference is kept);
    a key on one side only is left_only or right_only. E720 as `select` and `_side` say."""
    key, tolerance = check["key_column"], Decimal(check["tolerance"])
    left = _side(con, check["left_sql"], key, "left")
    right = _side(con, check["right_sql"], key, "right")
    out: Lines = {}
    for at in sorted(set(left) | set(right)):
        (l_amount, l_source), (r_amount, r_source) = (
            left.get(at, (None, None)),
            right.get(at, (None, None)),
        )
        kind = kind_of(l_amount, r_amount)
        note = None
        if kind == "difference" and abs(l_amount - r_amount) <= tolerance:  # type: ignore[operator]
            kind, note = "matched", f"within the tolerance of {tolerance}"
        line = make_line(LEVEL, at[1], l_amount, r_amount, l_source, r_source, kind=kind,
                         note=note)  # fmt: skip
        out.setdefault(at[0], []).append(line)
    return out


def preview(con: duckdb.DuckDBPyConnection, check: dict[str, Any]) -> dict[str, Any]:
    """What the check returns now, as the proposal keeps it: the count, the periods and the first
    rows (flags) or lines that differ (compare)."""
    if check["form"] == "flags":
        rows = flag_rows(con, check["sql_text"])
        return {"count": len(rows), "periods": sorted({r["period"] for r in rows}),
                "rows": rows[:SHOWN]}  # fmt: skip
    lines = compare_lines(con, check)
    every = [{"period": p, **line} for p, found in lines.items() for line in found]
    differ = [line for line in every if line["kind"] != "matched"]
    return {"count": len(every), "differences": len(differ), "periods": sorted(lines),
            "lines": differ[:SHOWN]}  # fmt: skip


def as_text(value: Any) -> str:
    """JSON of a preview or rows: exact decimals and dates as text."""
    return json.dumps(value, default=str, sort_keys=True)

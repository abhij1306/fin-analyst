"""Stock register (SPEC-23 row 7): rows of `fin ingest <co> <file> --kind stock`, the summary,
and the check of the stock total against the inventories the statements give.

A stock summary lists the items of one period (header line "1-Apr-2024 to 31-Mar-2025"), read
with a column profile (`templates/profiles/stock_summary.toml`, `fin.extract.ledger`): item, stock
group, unit of measure, and the opening, inward, outward and closing quantity and value. Only the
item and its closing value are needed: with no group column an item's group is its sheet's name,
with no unit column its unit is `NO_UNIT`. The file's own ageing (value columns such as "1-2 years",
"Over 2 years") and last issue date are kept when the profile maps them: view stock_age. Its period
is read like a trial balance's (E808) and a later file of the period supersedes the earlier
(`fin.diligence.sources`). Every cell is kept as filed: a blank quantity or value is NULL, never 0.
A row with other cells but no item, or a blank group or unit where the file has the column, is left
out, and a figure that cannot be read is stored blank: each is a finding (`fin.unread`).

`inventory_findings`: the summed closing value of each loaded summary against the standalone
`inventories` of the same period in the statements (view stock_vs_inventories); a difference
beyond the cross-document tolerance is a finding (`stock_vs_inventories`) on the summary, never a
repair.

`movement_findings`: each item's closing quantity against its opening plus inwards less outwards
(view stock_movement); an item that does not tie is a finding (`stock_movement`), never a repair.
Only quantities are tied: an export may show outwards at the sale value. An item with a blank
quantity is not tied (blank is not 0) and the load says how many.

Its stock groups are mapped to inventory classes in review (`fin.diligence.stock_groups`).
"""

from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.rows import fetch_dicts
from fin.diligence.loading import clean_text
from fin.diligence.payroll import day, money, read
from fin.extract.ledger import SheetRow, Table, number
from fin.extract.profiles import Profile, norm
from fin.findings import record
from fin.unread import left_out, no_rows

CHECK = "stock_vs_inventories"
MOVEMENT = "stock_movement"
NO_UNIT = "not stated"
MOVES = ("opening", "inward", "outward", "closing")
COLUMNS = (
    'file_id, sheet, "row", item, stock_group, unit_of_measure, godown, '
    + ", ".join(f"{m}_quantity, {m}_value" for m in MOVES)
    + ", run_id, aged_over_1_year, aged_over_2_years, last_issue"
)
OVER_2 = ("aged_over_2_years", ("aged_2_to_3_years", "aged_over_3_years"))
OVER_1 = ("aged_over_1_year", ("aged_1_to_2_years",))


def _quantity(value: Any, _profile: Profile, where: str) -> Decimal | None:
    if clean_text(value) is None:
        return None
    return number(value, where)


def _is_total(r: SheetRow, profile: Profile) -> bool:
    return r.is_named(profile.skip) or any(
        isinstance(v, str) and norm(v) in profile.skip for v in r.cells.values()
    )


def _row(r: SheetRow, file: dict[str, Any], run_id: str, profile: Profile) -> list[Any] | None:
    """The row's values; None when it has no item, group or unit of measure (left out, noted)."""
    cells = r.cells
    where = f"{file['file_name']} {r.sheet}!row {r.row}"
    bare = {"item": None, "stock_group": r.sheet, "unit_of_measure": NO_UNIT}
    named = {f: clean_text(cells.get(f, absent)) for f, absent in bare.items()}
    missing = [f.replace("_", " ") for f, v in named.items() if v is None]
    if missing:
        left_out(r.sheet, r.row, f"{where}: no {' or '.join(missing)}", cells)
        return None
    amounts = []
    for move in MOVES:
        amounts.append(read(cells, f"{move}_quantity", _quantity, profile, where))
        amounts.append(read(cells, f"{move}_value", money, profile, where))
    return [file["file_id"], r.sheet, r.row, *named.values(), clean_text(cells.get("godown")),
            *amounts, run_id, *_age(cells, profile, where)]  # fmt: skip


def _aged(amounts: dict[str, Decimal | None], whole: str, parts: tuple[str, ...]) -> Decimal | None:
    """The value held longer than an age: the column that says so, else the sum of its bands (a
    blank band beside a filled one is nil); None when the row has none of them or the file lacks
    the column of a band."""
    if amounts.get(whole) is not None:
        return amounts[whole]
    if any(p not in amounts for p in parts):
        return None
    given = [v for p in parts if (v := amounts[p]) is not None]
    return sum(given, Decimal(0)) if given else None


def _age(cells: dict[str, Any], profile: Profile, where: str) -> list[Any]:
    """The value over one year and over two, and the last issue date, as the file ages its stock.
    An age with a band fin cannot read is not known."""
    fields = [f for whole, parts in (OVER_1, OVER_2) for f in (whole, *parts) if f in cells]
    amounts = {f: read(cells, f, money, profile, where) for f in fields}
    for f in fields:
        if amounts[f] is None and clean_text(cells[f]) is not None:
            del amounts[f]
    over_2 = _aged(amounts, *OVER_2)
    if over_2 is not None or OVER_2[0] in amounts or all(p in amounts for p in OVER_2[1]):
        amounts["over_2"] = over_2
    over_1 = _aged(amounts, OVER_1[0], (*OVER_1[1], "over_2"))
    return [over_1, over_2, read(cells, "last_issue", day, profile, where)]


def rows(table: Table, file: dict[str, Any], run_id: str) -> list[list[Any]]:
    """The `stock_lines` values (`COLUMNS`) of the table's rows. A row with no item, group or unit
    of measure is left out, a figure that does not parse is blank (each noted)."""
    profile = table.profile
    found = (_row(r, file, run_id, profile) for r in table.rows if not _is_total(r, profile))
    out = [row for row in found if row is not None]
    if not out:
        no_rows(file["file_name"], "item row")
    return out


def summary(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> list[str]:
    """What to show after a load: items, groups, units and the blank closing values."""
    found = con.execute(
        "SELECT count(*), count(DISTINCT stock_group), count(DISTINCT unit_of_measure), "
        "count(*) - count(closing_value) FROM stock_lines WHERE file_id = ?",
        [file["file_id"]],
    ).fetchall()
    count, groups, units, blank = found[0]
    lines = [f"stock summary {file['period']}: {count} items in {groups} groups, {units} units"]
    if blank:
        lines.append(f"{blank} items have a blank closing value (not known, not counted as 0)")
    return lines


def _finding(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "file_name": r["file_name"],
        "check_name": CHECK,
        "finding": "stock_differs",
        "statement": "stock_summary",
        "scope": "standalone",
        "period": r["period"],
        "label": "inventories",
        "fin_value": r["stock_closing"],
        "other_value": r["inventories"],
        "difference": r["difference"],
        "fin_source": r["source"],
        "other_file": r["books_file"],
        "other_source": r["books_source"],
        "message": (
            f"the stock summary's closing value for {r['period']} differs from the inventories "
            "the statements give (view stock_vs_inventories); rows kept as filed"
        ),
    }


def inventory_findings(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file_id: int, tolerance: Decimal
) -> list[str]:
    """Record the stock against inventories finding of the summary `file_id`; the lines to
    show (also when the statements give no inventories for the period)."""
    found = fetch_dicts(con, "SELECT * FROM stock_vs_inventories WHERE file_id = ?", [file_id])
    differ = [
        r for r in found
        if r["difference"] is not None and abs(r["difference"]) > tolerance
    ]  # fmt: skip
    where = f"file_id = ? AND check_name = '{CHECK}'"
    record(run, company, con, [_finding(r) for r in differ], where, [file_id], file_id)
    lines = []
    for r in found:
        if r["blank_values"]:
            lines.append(f"{r['blank_values']} items have a blank closing value: the stock total "
                         f"for {r['period']} is not compared with inventories")  # fmt: skip
        elif r["inventories"] is None:
            lines.append(f"no standalone inventories figure for {r['period']} in the loaded "
                         "statements (a stock register is compared with the standalone "
                         "statements; consolidated ones are not compared); the stock total is not "
                         "checked yet: a statements load compares it")  # fmt: skip
        elif r in differ:
            lines.append(f"finding: the stock total for {r['period']} differs from inventories "
                         f"(findings, not failures): `fin findings list {company}`")  # fmt: skip
        else:
            lines.append(f"stock total for {r['period']} agrees with inventories")
    return lines


def recheck_inventories(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, tolerance: Decimal
) -> None:
    """Compare every current stock summary with inventories again: a statements load or delete
    after the stock register changes the figure it is compared with, so the difference is a
    finding whichever came second."""
    for (file_id,) in con.execute("SELECT DISTINCT file_id FROM stock_current").fetchall():
        inventory_findings(run, company, con, file_id, tolerance)


def _movement(r: dict[str, Any]) -> dict[str, Any]:
    item = r["item"] + (f" ({r['godown']})" if r["godown"] else "")
    return {
        "file_name": r["file_name"],
        "check_name": MOVEMENT,
        "finding": "stock_movement_differs",
        "statement": "stock_summary",
        "scope": "standalone",
        "period": r["period"],
        "label": item,
        "fin_value": r["closing_quantity"],
        "other_value": r["expected_quantity"],
        "difference": r["difference"],
        "fin_source": f"{r['sheet']}!row {r['row']}",
        "message": (
            f"{item}: the closing quantity ({r['unit_of_measure']}) is not the opening plus "
            "inwards less outwards (view stock_movement); rows kept as filed"
        ),
    }


def movement_findings(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file_id: int
) -> list[str]:
    """Record the items of the summary `file_id` whose quantities do not tie; the lines to show."""
    found = fetch_dicts(con, "SELECT * FROM stock_movement WHERE file_id = ?", [file_id])
    differ = [r for r in found if r["difference"] is not None and r["difference"] != 0]
    where = f"file_id = ? AND check_name = '{MOVEMENT}'"
    record(run, company, con, [_movement(r) for r in differ], where, [file_id], file_id)
    lines = []
    if differ:
        lines.append(
            f"finding: {len(differ)} items whose closing quantity is not opening + inwards - "
            f"outwards (findings, not failures): `fin findings list {company}`"
        )
    if blank := sum(r["difference"] is None for r in found):
        lines.append(f"{blank} items have a blank quantity: their movement is not tied")
    return lines

"""GST returns (docs/product.md F6): `fin ingest <co> <file> --kind gst --profile gstr1|gstr3b`.

The file is read like a trial balance (`fin.extract.ledger.read_table`, a `gst` profile) and loaded
by `fin.diligence.sources` in one transaction, stored as its return (`source_files.kind` 'gstr1' or
'gstr3b'), so a later file of the same return and period supersedes the earlier one. Each row is one
return month (`gst_returns`, db/schema/fdd_gst.sql) with its sheet and row. Nothing is refused;
each of these is a finding (`fin.unread`): a row whose month cannot be read, or whose month an
earlier row gave (one row per month), is left out; a month outside the file's period is loaded as
filed; a figure that cannot be read is stored blank. Months of the period with no row are listed
(a return not filed is for a query). A blank figure is stored NULL (unknown), never 0: the
reconciliations list its month as not compared. A GSTR-3B that prints its credit by tax head has
`itc` as their sum.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.rows import insert_rows
from fin.extract.ledger import SheetRow, Table, amount
from fin.extract.profiles import GST_RETURNS, Profile, norm
from fin.unread import Unreadable, cell, keep_out, no_rows, note

RETURNS = GST_RETURNS
AMOUNTS = ("taxable_value", "igst", "cgst", "sgst", "cess")
EXTRA_3B = ("itc", "rcm_liability", "paid_cash", "paid_credit")
ZERO = Decimal("0.00")
COLUMNS = (
    'file_id, sheet, "row", return_type, period, month, '
    + ", ".join((*AMOUNTS, *EXTRA_3B))
    + ", has_cess, run_id"
)


def stored_kind(kind: str, content: Any) -> str:
    """The source_files kind of a file loaded with `--kind`: a gst file is stored as its return."""
    return content.profile.gst_return if kind == "gst" else kind


def month_of(value: Any, profile: Profile, where: str) -> date:
    """The first day of the month a cell names (an Excel date, or text in the profile's
    month_format). Unreadable otherwise."""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.replace(day=1)
    if isinstance(value, str):
        for form in profile.month_format:
            try:
                return datetime.strptime(value.strip(), form).date().replace(day=1)
            except ValueError:
                continue
    raise Unreadable(
        f"{where}: {value!r} is not a month ({' or '.join(profile.month_format)}, profile "
        f"{profile.name})"
    )


def figure(value: Any, profile: Profile, where: str) -> Decimal | None:
    """A return figure in rupees; a blank cell is unknown (None), never 0. Unreadable for text."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return amount(value, profile, where)


def months_between(start: date, end: date) -> list[date]:
    """The first day of every month from start's to end's."""
    out, day = [], start.replace(day=1)
    while day <= end:
        out.append(day)
        day = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return out


def rows(table: Table, file: dict[str, Any], run_id: str) -> list[list[Any]]:
    """The `gst_returns` values (COLUMNS) of the table's month rows; what is not read is noted
    (see the module)."""
    profile, name = table.profile, file["file_name"]
    first, last = file["period_start"].replace(day=1), file["period_end"]
    is_3b = profile.gst_return == "gstr3b"
    seen: dict[date, int] = {}
    out = []
    for r in table.rows:
        month_cell = r.cells.get("month")
        if r.is_named(profile.skip) or (
            isinstance(month_cell, str) and norm(month_cell) in profile.skip
        ):
            continue
        where, at = f"{name} {r.sheet}!{r.row}", f"{r.sheet}!{r.row}"
        month = _new_month(r, profile, where, seen)
        if month is None:
            continue
        if not first <= month <= last:
            note(
                at,
                "outside_period",
                f"{where}: {month:%b-%Y} is outside the file's period {file['period']} "
                f"({file['period_start']} to {last}); loaded as filed",
                month_cell,
            )
        fields = [*AMOUNTS, *(EXTRA_3B if is_3b else ())]
        found = {f: _figure(r.cells.get(f), profile, f"{where} {f}") for f in fields}
        by_head = [f for f in r.cells if f.startswith("itc_")]
        if by_head and "itc" not in r.cells:
            heads = [_figure(r.cells[f], profile, f"{where} {f}") for f in by_head]
            found["itc"] = sum((v or ZERO for v in heads), ZERO) if None not in heads else None
        values = [found[f] for f in AMOUNTS]
        extra = [found.get(f) for f in EXTRA_3B]
        out.append(
            [
                file["file_id"],
                r.sheet,
                r.row,
                profile.gst_return,
                file["period"],
                month,
                *values,
                *extra,
                "cess" in r.cells,
                run_id,
            ]
        )
    if not out:
        no_rows(name, "month rows")
    return out


def _new_month(r: SheetRow, profile: Profile, where: str, seen: dict[date, int]) -> date | None:
    """The row's month, added to `seen`; None (the row left out, noted) when it cannot be read or
    an earlier row gave it."""
    with keep_out(r.sheet, r.row, r.cells):
        month = month_of(r.cells.get("month"), profile, where)
        if month in seen:
            raise Unreadable(f"{where}: {month:%b-%Y} is also on row {seen[month]}")
        seen[month] = r.row
        return month
    return None


def _figure(value: Any, profile: Profile, where: str) -> Decimal | None:
    return cell(lambda: figure(value, profile, where), where, value)


def load(run: Run, con: duckdb.DuckDBPyConnection, table: Table, file: dict[str, Any]) -> list[str]:
    """Insert the return's month rows; the lines to show."""
    found = rows(table, file, run.run_id)
    insert_rows(con, "gst_returns", found, COLUMNS)
    have = {row[5] for row in found}
    missing = [m for m in months_between(file["period_start"], file["period_end"]) if m not in have]
    what = table.profile.gst_return.upper().replace("GSTR", "GSTR-")
    lines = [f"{what} {file['period']}: {len(found)} months"]
    if missing:
        lines.append(
            f"{len(missing)} months of the period have no row (not filed, or not in this file): "
            + ", ".join(f"{m:%Y-%m}" for m in missing)
        )
    return lines

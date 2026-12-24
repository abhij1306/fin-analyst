"""Orderbook (docs/product.md F7): rows of `fin ingest <co> <file> --kind orderbook`, and what to
show.

An orderbook lists the customer orders as at a date (title line "Orderbook as at 31-Mar-2025"), read
with a column profile (`templates/profiles/orderbook.toml`, `fin.extract.ledger`). Its period is the
engagement period (or the stub) that contains the as-at date, as for a payroll snapshot. Customer
names are stored as tokens (the registers' tokens: the same customer is the same token). Order
value and billed to date are kept in the order's currency; only INR orders count in rupees. A blank
billed-to-date cell is NULL (counted as not billed, and shown), but in a file with no billed
figure at all the unbilled value is not known; a row with other cells but no
customer, order number or value fin can read is left out, and a date or amount that cannot be read
is stored blank: each is a finding (`fin.unread`).
"""

from datetime import date
from typing import Any

import duckdb

from fin.diligence.loading import clean_text
from fin.diligence.mask import Masker
from fin.diligence.payroll import money, read
from fin.extract.ledger import SheetRow, Table, parse_date
from fin.extract.profiles import Profile, norm
from fin.unread import Unreadable, keep_out, no_rows

COLUMNS = (
    'file_id, sheet, "row", as_at, customer, order_no, order_date, value, currency, start_date, '
    "end_date, billed, run_id"
)


def _day(value: Any, profile: Profile, where: str) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    found = parse_date(value, profile, where)
    if found is None:
        raise Unreadable(
            f"{where}: {str(value).strip()!r} is not a date (profile {profile.name} reads "
            f"{profile.formats})"
        )
    return found


def rows(table: Table, file: dict[str, Any], run_id: str, masker: Masker) -> list[list[Any]]:
    """The `orderbook_lines` values (`COLUMNS`) of the table's rows. A row with no customer, order
    number or order value is left out, a date or amount that does not parse is blank (each
    noted)."""
    profile, out = table.profile, []
    for r in table.rows:
        cells = r.cells
        customer, order_no = clean_text(cells.get("customer")), clean_text(cells.get("order_no"))
        if r.is_named(profile.skip) or any(
            t is not None and norm(t) in profile.skip for t in (customer, order_no)
        ):
            continue
        with keep_out(r.sheet, r.row, cells):
            out.append(_row(r, file, run_id, masker, (profile, table.end)))
    if not out:
        no_rows(file["file_name"], "order row")
    return out


def _row(
    r: SheetRow, file: dict[str, Any], run_id: str, masker: Masker, read_as: tuple[Profile, date]
) -> list[Any]:
    """An order row's values. Unreadable when it has no customer, order number or value."""
    profile, as_at = read_as
    cells, where = r.cells, f"{file['file_name']} {r.sheet}!row {r.row}"
    customer, order_no = clean_text(cells.get("customer")), clean_text(cells.get("order_no"))
    value = money(cells.get("value"), profile, f"{where} value")
    if customer is None or order_no is None or value is None:
        found = (("customer", customer), ("order number", order_no), ("value", value))
        raise Unreadable(f"{where}: no {next(what for what, got in found if got is None)}")
    currency = (clean_text(cells.get("currency")) or profile.currency).upper()
    return [
        file["file_id"],
        r.sheet,
        r.row,
        as_at,
        masker.token("customer", customer),
        order_no,
        read(cells, "order_date", _day, profile, where),
        value,
        currency,
        read(cells, "start_date", _day, profile, where),
        read(cells, "end_date", _day, profile, where),
        read(cells, "billed", money, profile, where),
        run_id,
    ]


def summary(con: duckdb.DuckDBPyConnection, file: dict[str, Any], masker: Masker) -> list[str]:
    """What to show after an orderbook load: orders, masking and what fin cannot count."""
    row = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE value_inr IS NULL), "
        "count(*) FILTER (WHERE rate IS NOT NULL), "
        "count(*) FILTER (WHERE billed IS NULL), count(*) FILTER (WHERE end_date IS NULL) "
        "FROM orderbook_valued WHERE file_id = ?",
        [file["file_id"]],
    ).fetchone()
    assert row is not None
    count, foreign, converted, blank, no_end = row
    unknown = blank == count
    lines = [
        f"orderbook {file['period']}: {count} orders as at {file['period_end'].isoformat()}, "
        f"{masker.added} names newly masked"
    ]
    for n, what in (
        (
            foreign,
            "orders not in INR with no rate stated as at that date (no rupee amount; state one "
            "with `fin engagement rate`)",
        ),
        (converted, "orders not in INR converted at the rate the user stated"),
        (blank if unknown else 0, "orders and no billed to date: unbilled value not known"),
        (0 if unknown else blank, "orders with billed to date blank (counted as not billed)"),
        (no_end, "orders with no end date (backlog not spread over a term)"),
    ):
        if n:
            lines.append(f"{n} {what}")
    return lines

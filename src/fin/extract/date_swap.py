"""Dates whose day and month Excel swapped. A dd/mm/yyyy export opened with US settings has its
dates up to the 12th turned into real dates, month first, and the later ones left as text: a date
column holding real dates on days 1 to 12 only, beside text dates after the 12th only.

`settle` notes such a column (`fin.unread`: the file is held and the user asked), or with `swap`
(`fin ingest --swap-dates`, the user's answer) swaps its real dates back."""

from collections.abc import Iterable
from datetime import date

from fin.extract.ledger import SheetRow, parse_date
from fin.extract.profiles import Profile
from fin.unread import note

FIELDS = {
    "registers": (
        "invoice_date", "contract_start", "contract_end", "service_start", "service_end",
        "booked_on", "dispatched_on", "received_on",
    ),
    "ledger_vouchers": ("date",),
    "bank": ("date",),
    "gst": ("invoice_date",),
}  # fmt: skip
ENOUGH = 3
LAST_MONTH = 12


def _looks_swapped(rows: list[SheetRow], field: str, profile: Profile) -> tuple[int, int] | None:
    """(real dates, text dates) of the column when it looks swapped, else None."""
    real = [v for r in rows if isinstance(v := r.cells.get(field), date)]
    if len(real) < ENOUGH or any(v.day > LAST_MONTH for v in real):
        return None
    texts = [v for r in rows if isinstance(v := r.cells.get(field), str)]
    days = [d for v in texts if (d := parse_date(v, profile)) is not None]
    if len(days) < ENOUGH or any(d.day <= LAST_MONTH for d in days):
        return None
    return len(real), len(days)


def settle(
    rows: Iterable[SheetRow], kind: str, profile: Profile, name: str, *, swap: bool
) -> list[str]:
    """Note each date column that looks swapped, or swap it back; the lines to show."""
    sheets: dict[str, list[SheetRow]] = {}
    for row in rows:
        sheets.setdefault(row.sheet, []).append(row)
    said = []
    for sheet, its_rows in sheets.items():
        for field in FIELDS.get(kind, ()):
            found = _looks_swapped(its_rows, field, profile)
            if found is None:
                continue
            column = f"{sheet} {field.replace('_', ' ')}"
            if swap:
                _swap(its_rows, field)
                said.append(f"{column}: day and month of {found[0]} dates swapped (--swap-dates)")
                continue
            note(
                f"{sheet} {field}",
                "dates_swapped",
                f"{name} {column}: day and month look swapped. All {found[0]} real dates are on "
                f"days 1 to 12 and all {found[1]} dates kept as text are after the 12th, as when "
                "Excel with US settings opens a day-first export. If the user agrees, load it "
                "again with --swap-dates (it supersedes this copy); accepted, the dates stay as "
                "filed",
            )
    if swap and not said:
        said.append("--swap-dates: no date column looks swapped; every date read as filed")
    return said


def _swap(rows: list[SheetRow], field: str) -> None:
    for row in rows:
        value = row.cells.get(field)
        if isinstance(value, date):
            row.cells[field] = value.replace(month=value.day, day=value.month)

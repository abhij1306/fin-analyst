"""The voucher lines of an export that is not a Ledger Vouchers export: one flat table with the
ledger of each line in a column, or Tally's Day Book (docs/product.md D2).

- A flat table (the profile maps `ledger`): each dated row is a line of the ledger it names.
- A Day Book (a line above the column header says "Day Book"): each dated row starts a voucher and
  is its first line, its particulars the ledger; the undated rows with an amount below it are the
  voucher's other lines, an undated row with none its narration. An export without those rows
  shows one side of each voucher only: nothing is loaded from it, with one finding asking for an
  export that shows both.

Neither prints a ledger's balance, so its ledgers have no opening or closing to check. A line's
particulars, where the file has no such column, are the one ledger on the other side of its voucher
(none when there are several), as Tally prints them.
"""

import re
from dataclasses import replace
from decimal import Decimal

from fin.diligence.tally import Block, Entry, is_skipped, ledger_entries, text_of, undated_amount
from fin.extract.ledger import Table, amount
from fin.extract.source_period import parse_date
from fin.unread import Unreadable, keep_out, no_rows, note

DAY_BOOK = re.compile(r"\bday\s?book\b", re.IGNORECASE)
Vouchers = dict[tuple[object, ...], list[Entry]]


def is_flat(table: Table) -> bool:
    return "ledger" in table.fields


def is_day_book(table: Table) -> bool:
    return any(DAY_BOOK.search(line) for lines in table.above.values() for line in lines)


def read_lines(table: Table, file_name: str) -> tuple[list[Entry], list[Block]]:
    """The voucher lines and the ledgers of the export (`fin.diligence.tally.ledger_entries`)."""
    if is_flat(table):
        vouchers = _flat(table, file_name)
    elif is_day_book(table):
        vouchers = _day_book(table, file_name)
        if _one_sided(vouchers, file_name):
            return [], []
    else:
        return ledger_entries(table, file_name)
    out = [e for lines in vouchers.values() for e in _facing(lines)]
    if not out:
        no_rows(file_name, "voucher line (a dated row)")
    out.sort(key=lambda e: (e.sheet, e.row))
    blocks: dict[str, Block] = {}
    for e in out:
        blocks.setdefault(e.ledger, Block(e.sheet, e.row, e.ledger))
    return out, list(blocks.values())


def _flat(table: Table, file_name: str) -> Vouchers:
    """The lines by voucher (date, type and number; a line with no number is on its own)."""
    profile, out = table.profile, {}
    for r in table.rows:
        where = f"{file_name} {r.sheet}!{r.row}"
        if is_skipped(r, profile):
            continue
        when = parse_date(r.cells.get("date"), profile, where)
        if when is None:
            undated_amount(r, profile, where)
            continue
        with keep_out(r.sheet, r.row, r.cells):
            ledger = text_of(r.cells.get("ledger"))
            if not ledger:
                raise Unreadable(f"{where}: a voucher line with no ledger")
            kind, number = (text_of(r.cells.get(f)) for f in ("voucher_type", "voucher_no"))
            debit = amount(r.cells.get("debit"), profile, where, "dr")
            credit = amount(r.cells.get("credit"), profile, where, "cr")
            said, narration, reference = (
                text_of(r.cells.get(f)) for f in ("particulars", "narration", "reference")
            )
            line = Entry(r.sheet, r.row, ledger, when, said, kind, number, debit, credit,
                         narration, reference)  # fmt: skip
            key = (when, kind, number) if number else (r.sheet, r.row)
            out.setdefault(key, []).append(line)
    return out


def _day_book(table: Table, file_name: str) -> Vouchers:
    profile = table.profile
    out: Vouchers = {}
    voucher: list[Entry] = []
    for r in table.rows:
        where = f"{file_name} {r.sheet}!{r.row}"
        if is_skipped(r, profile):
            continue
        when = parse_date(r.cells.get("date"), profile, where)
        said = text_of(r.cells.get("particulars"))
        moves = any(text_of(r.cells.get(f)) for f in ("debit", "credit"))
        if when is None and not moves:
            voucher[:] = [replace(e, narration=e.narration or said) for e in voucher]
            continue
        if when is None and text_of(r.cells.get("date")):
            voucher = []
        if when is None and not voucher:
            undated_amount(r, profile, where)
            continue
        with keep_out(r.sheet, r.row, r.cells):
            if when is not None:
                voucher = []
                kind, number = (text_of(r.cells.get(f)) for f in ("voucher_type", "voucher_no"))
            else:
                when, kind, number = voucher[0].date, voucher[0].voucher_type, voucher[0].voucher_no
            debit = amount(r.cells.get("debit"), profile, where, "dr")
            credit = amount(r.cells.get("credit"), profile, where, "cr")
            if not said:
                raise Unreadable(f"{where}: a voucher line with no ledger")
            if not voucher:
                out[r.sheet, r.row] = voucher
            narration, reference = (text_of(r.cells.get(f)) for f in ("narration", "reference"))
            voucher.append(Entry(r.sheet, r.row, said, when, "", kind, number, debit, credit,
                                 narration, reference))  # fmt: skip
    return out


def _facing(lines: list[Entry]) -> list[Entry]:
    """The lines of one voucher, each without particulars given the one ledger it faces."""
    debits = {e.ledger for e in lines if e.debit}
    credits = {e.ledger for e in lines if e.credit}
    out = []
    for e in lines:
        other = credits if e.debit else debits
        facing = next(iter(other)) if len(other) == 1 else ""
        out.append(e if e.particulars else replace(e, particulars=facing))
    return out


def _one_sided(vouchers: Vouchers, file_name: str) -> bool:
    """Whether the Day Book shows one side of most vouchers (noted); the few that do not balance
    in one that shows both are a finding of their own."""
    odd = [v for v in vouchers.values() if sum((e.debit - e.credit for e in v), Decimal(0))]
    if len(odd) * 2 > len(vouchers):
        note(
            file_name,
            "day_book_one_sided",
            f"{file_name}: a Day Book that shows one side of its vouchers ({len(odd)} of "
            f"{len(vouchers)} do not balance), so nothing is loaded from it. Ask for the Ledger "
            "Vouchers export with all ledgers, or the Day Book in detailed format",
        )
        return True
    if odd:
        first = odd[0][0]
        note(
            f"{first.sheet}!{first.row}",
            "voucher_unbalanced",
            f"{file_name}: {len(odd)} of {len(vouchers)} vouchers do not balance, the first "
            f"{first.voucher_type} {first.voucher_no} of {first.date}; loaded as filed",
        )
    return False

"""GSTR-2B (SPEC-20): `fin ingest <co> <file> --kind gst --profile gstr2b`.

The portal's Excel download is read like the other GST files (`fin.extract.ledger.read_table`, a
`gst` profile with `gst_return = "gstr2b"`): its B2B and B2B-CDNR sheets, one row per supplier
document, under a two-row header (templates/profiles/gstr2b.toml; the layout and its sources:
docs/decisions/README.md, "Forensic tests"). Loaded by `fin.diligence.sources` in one transaction
and stored as 'gstr2b' (`gstr2b_lines`, db/schema/fdd_gst.sql). The supplier's trade or legal name
is masked as kind `vendor` on load, so it shares the purchase register's token; the GSTIN is not
stored. A credit note's values are stored negative; a blank invoice value is stored as unknown, a
blank tax head as
0. Nothing is refused; each of these is a finding (`fin.unread`): a row with no supplier name,
document number, taxable value or document date fin can read is left out; a filing date that cannot
be read is stored blank; a document date outside the file's period, or the same supplier and
document twice, is loaded as filed.

A sheet with one total a supplier and no documents loads one row a supplier, its document number and
type `SUPPLIER_TOTAL`, dated the last day of the file's period.
"""

from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.rows import insert_rows
from fin.diligence.mask import Masker
from fin.extract.ledger import SheetRow, Table, amount, parse_date
from fin.extract.profiles import norm
from fin.periods import months_between
from fin.unread import Unreadable, cell, keep_out, no_rows, note

AMOUNTS = ("invoice_value", "taxable_value", "igst", "cgst", "sgst", "cess")
SUPPLIER_TOTAL = "supplier total"
COLUMNS = (
    'file_id, sheet, "row", period, vendor, invoice_no, document_type, invoice_date, '
    + ", ".join(AMOUNTS)
    + ", return_period, filing_date, itc_available, run_id"
)


def _text(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _signed(value: Any, sign: Decimal | None, profile: Any, where: str) -> Decimal | None:
    """An amount with the document's sign (None: as filed); None when the cell is blank."""
    if not _text(value):
        return None
    filed = amount(value, profile, where)
    return filed if sign is None else sign * abs(filed)


def _document_date(r: SheetRow, file: dict[str, Any], profile: Any, where: str) -> date:
    """The document date; one outside the file's period is noted (before a file of less than a
    year is usual: suppliers report late). Unreadable when not a date."""
    filed = r.cells.get("invoice_date")
    day = parse_date(filed, profile, where)
    if day is None:
        raise Unreadable(f"{where}: document date {filed!r} is not a date")
    first, last = file["period_start"], file["period_end"]
    if day > last or (day < first and months_between(first, last) >= 12):
        note(
            f"{r.sheet}!{r.row}",
            "outside_period",
            f"{where}: document date {day} is outside the file's period {file['period']} "
            f"({file['period_start']} to {file['period_end']}); loaded as filed",
            filed,
        )
    return day


def _amounts(r: SheetRow, kind: str, profile: Any, where: str) -> list[Decimal | None]:
    """AMOUNTS with the sign of the document's type, as filed when it states none: a blank invoice
    value stays None, a blank tax head is 0, and a tax head the file has no column for is None."""
    sign = Decimal(-1) if norm(kind) == "credit note" else Decimal(1)
    if kind == SUPPLIER_TOTAL or not _text(r.cells.get("document_type")):
        sign = None
    value, taxable, *taxes = [_signed(r.cells.get(f), sign, profile, where) for f in AMOUNTS]
    if taxable is None:
        raise Unreadable(f"{where}: no taxable value")
    blank = (Decimal("0.00") if field in r.cells else None for field in AMOUNTS[2:])
    return [value, taxable, *(t if t is not None else b for t, b in zip(taxes, blank, strict=True))]


def _by_document(profile: Any) -> bool:
    return "invoice_no" in profile.columns.values()


def _filing_date(r: SheetRow, profile: Any, where: str) -> date | None:
    """The filing date; None when blank, or when it cannot be read (noted)."""
    filed = r.cells.get("filing_date")

    def read() -> date | None:
        filed_on = parse_date(filed, profile, where) if _text(filed) else None
        if _text(filed) and filed_on is None:
            raise Unreadable(f"{where}: filing date {filed!r} is not a date")
        return filed_on

    return cell(read, f"{where} filing date", filed)


def rows(table: Table, file: dict[str, Any], run_id: str, masker: Masker) -> list[list[Any]]:
    """The `gstr2b_lines` values (COLUMNS) of the table's rows; what is not read is noted (see
    the module)."""
    profile, name = table.profile, file["file_name"]
    seen: dict[tuple[str, str], str] = {}
    out = []
    for r in table.rows:
        vendor, number = _text(r.cells.get("vendor")), _text(r.cells.get("invoice_no"))
        if r.is_named(profile.skip) or norm(vendor) in profile.skip or norm(number) in profile.skip:
            continue
        with keep_out(r.sheet, r.row, r.cells):
            out.append(_row(r, file, run_id, masker, (profile, seen)))
    if not out:
        no_rows(name, "supplier document")
    return out


def _row(
    r: SheetRow,
    file: dict[str, Any],
    run_id: str,
    masker: Masker,
    read_as: tuple[Any, dict[tuple[str, str], str]],
) -> list[Any]:
    """One supplier document's values (`read_as`: the profile and the documents seen); a
    repeat is noted. Unreadable
    without a supplier name, document number, document date or taxable value."""
    (profile, seen), where = read_as, f"{file['file_name']} {r.sheet}!{r.row}"
    vendor, number = _text(r.cells.get("vendor")), _text(r.cells.get("invoice_no"))
    if not _by_document(profile):
        number = SUPPLIER_TOTAL
    if not vendor or not number:
        raise Unreadable(f"{where}: no supplier name or document number")
    if _by_document(profile):
        day = _document_date(r, file, profile, where)
        kind = _text(r.cells.get("document_type")) or "Regular"
    else:
        day, kind = file["period_end"], SUPPLIER_TOTAL
    values = _amounts(r, kind, profile, where)
    key = (norm(vendor), f"{norm(kind)} {norm(number)}")
    if key in seen:
        note(
            f"{r.sheet}!{r.row}",
            "duplicate_document",
            f"{where}: the same supplier and document as {seen[key]}; both loaded as filed",
            number,
        )
    seen.setdefault(key, f"{r.sheet}!{r.row}")
    return [
        file["file_id"],
        r.sheet,
        r.row,
        file["period"],
        masker.token("vendor", vendor),
        number,
        kind,
        day,
        *values,
        _text(r.cells.get("return_period")) or None,
        _filing_date(r, profile, where),
        _text(r.cells.get("itc_available")) or None,
        run_id,
    ]


def load(
    run: Run, con: duckdb.DuckDBPyConnection, table: Table, file: dict[str, Any], masker: Masker
) -> list[str]:
    """Insert the file's supplier documents; the lines to show (counts only, no names)."""
    found = rows(table, file, run.run_id, masker)
    insert_rows(con, "gstr2b_lines", found, COLUMNS)
    notes = sum(1 for row in found if row[9] < 0)
    suppliers = len({row[4] for row in found})
    if not _by_document(table.profile):
        return [f"GSTR-2B {file['period']}: one total for each of {suppliers} suppliers"]
    return [
        f"GSTR-2B {file['period']}: {len(found)} supplier documents ({notes} credit notes) from "
        f"{suppliers} suppliers"
    ]

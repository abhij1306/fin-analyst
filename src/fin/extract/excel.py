"""Extract statement values from an Excel workbook (.xlsx, .xlsm; .xls through `fin.extract.xls`),
with sheet and cell.

Each sheet is read top to bottom:

1. The rows above the first header give the sheet's title text: the statement (balance sheet, profit
   and loss, cash flow) and the unit line ("₹ in Lakhs"), which may also stand in the header or
   under it. A sheet that names no statement or is titled as notes is skipped, and the outcome
   names it. A statement sheet with no unit line is read in the unit given (`unit`: the user's, or
   rupees as printed when none was stated, which its gates flag); called with no unit, the
   workbook fails (E203 naming every such sheet). A unit line in another currency is read as
   printed and flagged; fin does not convert it.
2. The header is the row naming the most periods above the first figures (`parse_period`: a month
   end, "31.03.2025", "31-Mar-25", an Excel date, "March 2025", or a financial year, "FY25",
   "2024-25", "Apr-Sep 2025", "H1 FY26"; "15.03.2025" is not a period), alone or after "As at",
   "Year ended" and the like. Each period cell starts a value column. A column's length comes from
   the nearest heading naming one; its scope from the nearest "Standalone" / "Consolidated" above
   it, else from the one scope the sheet names. A heading covers the
   columns it is merged over, or, typed once and not merged, the blank cells right of it in its
   row. A trailing "(Unaudited)" / "(Restated)" / "(Provisional)" or "*" is ignored. Two columns of
   one period and scope leave the sheet unread (E202): no figure is ever the sum of two columns.
3. Below the header, a row with a label and numbers in the period columns is a value row; a row
   with a label and no numbers is a section heading for the rows under it. Numbering in a column of
   its own ("(a)") is not a label. A row of numbers with no label that repeats the sum of the lines
   above it adds nothing and is left out; any other is not read and is named. So are a value cell
   that is not a number ("TBD", TRUE) and a column with figures and no period header. The
   signature block under the last figures is not read.
4. A later header under a statement title, or over the first lines of another statement, starts
   that statement, on the same sheet. The notes under a complete statement ("3. Share capital")
   are not read, and are named. Figures above the first header with a period, or under a titled
   header that names none, are held (E202).

A sheet fin cannot read is held (`HeldSheet`) and the others are read; when none can be, the
workbook fails with the first sheet's error (E201, E202).

Formula cells are read through the values Excel (or LibreOffice) cached when the file was saved. A
formula with no cached value is not read and is named in `held` (open the file in Excel, save it
and ingest it again). Everything in `held` becomes a finding on the document (`fin.validate`).
"""

import re
import zipfile
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from fin.audit.errors import (
    ActionInvalid,
    DocumentFailure,
    FileEncrypted,
    FileUnreadable,
    NoTablesFound,
    PeriodsNotDetected,
    UnitNotDetected,
)
from fin.extract.diagnostics import top_lines
from fin.extract.excel_headers import (
    NOTES,
    Column,
    Table,
    columns_of,
    figures_above,
    has_figures,
    is_figure,
    no_saved_value,
    statement_in,
    tables,
    unread_columns,
)
from fin.extract.excel_periods import header_value, parse_period, text_of
from fin.extract.units import parse_figure, to_rupees, unit_in
from fin.extract.xls import open_xls
from fin.map.normalize import normalize_label
from fin.periods import Calendar
from fin.unread import Unreadable

_OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")
_SIGNED_OFF = re.compile(r"\bon behalf of\b|\bour (?:attached )?report\b|\beven date\b")
_SIGNED = re.compile(
    r"\bchartered accountants?\b|\bintegral part\b|\bsignificant accounting policies\b"
    r"|\bdirectors?\b|\bpartner\b"
)
_A_TABLE = 3
_A_COVER = 40
_ROUNDING = Decimal("0.01")


@dataclass(frozen=True)
class ExcelValue:
    sheet: str
    cell: str
    statement: str
    scope: str | None
    section: str
    label: str
    raw: str
    unit_text: str
    unit: str
    period_end: date
    period: str
    months: int
    rupees: Decimal
    unit_given: bool = False


@dataclass(frozen=True)
class HeldSheet:
    """A statement sheet, or part of one, that was not read: its header (E202), a column with no
    period header, the statement, period and scope an earlier sheet gave, a row of figures with
    no label (`cell`, its first), or one value cell (`cell`, its text `raw`) that is not a
    number."""

    sheet: str
    statement: str
    error: DocumentFailure | Unreadable
    cell: str | None = None
    raw: str | None = None

    def as_dict(self) -> dict[str, object]:
        """As `documents.unread_pages` holds it (a page entry has `page` instead of `sheet`)."""
        failure = self.error if isinstance(self.error, DocumentFailure) else None
        return {
            "page": None,
            "sheet": self.sheet,
            "statement": self.statement,
            "code": failure.code if failure else None,
            "reason": failure.message if failure else str(self.error),
        } | ({"cell": self.cell, "raw": self.raw} if self.cell else {})


@dataclass(frozen=True)
class ExcelExtraction:
    """`skipped_sheets`: the sheets with something in them that were not read as a statement;
    `titles`: by sheet, each statement's title text and sign-off, and a cover's text."""

    values: list[ExcelValue]
    skipped_sheets: list[str]
    held: list[HeldSheet] = field(default_factory=list)
    titles: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _Reader:
    """What reading a workbook's sheets needs, and what it held and left out so far."""

    path: Path
    cal: Calendar
    unit: str | None
    scope: str
    held: list[HeldSheet] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    titles: list[tuple[str, str]] = field(default_factory=list)
    no_unit: list[UnitNotDetected] = field(default_factory=list)

    def where(self, sheet: Worksheet) -> str:
        return f"{self.path.name} sheet {sheet.title!r}"


def extract_workbook(
    path: Path,
    cal: Calendar,
    unit: str | None = None,
    *,
    scope: str = "standalone",
    sheets: Collection[str] = (),
) -> ExcelExtraction:
    """Extract every statement value; `unit` (lakh, crore, ...) is the one the user gave for
    sheets with no unit line, `scope` the one a sheet that names none has, `sheets` the only ones to
    read (all when empty; E008 for a name the workbook does not have). Raises E101, E102, E201,
    E202 or E203 (a statement sheet with no unit line and no `unit`)."""
    values_book = open_workbook(path, data_only=True)
    formula_book = open_workbook(path, data_only=False)
    unknown = [name for name in sheets if name not in values_book.sheetnames]
    if unknown:
        raise ActionInvalid(
            f"{path.name} has no sheet {', '.join(map(repr, unknown))}; its sheets are "
            f"{', '.join(map(repr, values_book.sheetnames))}. Nothing loaded"
        )
    reader = _Reader(path, cal, unit, scope)
    values: list[ExcelValue] = []
    for sheet in sorted(values_book.worksheets, key=lambda s: s.sheet_state != "visible"):
        if sheets and sheet.title not in sheets:
            continue
        for found in _sheet_values(reader, sheet, formula_book[sheet.title]):
            values.extend(_not_repeated(reader, sheet, found, values))
    if reader.no_unit:
        raise _which_unit(path, reader.no_unit)
    if not values:
        raise _nothing_read(reader)
    return ExcelExtraction(values, reader.skipped, reader.held, reader.titles)


def _nothing_read(reader: _Reader) -> DocumentFailure:
    """The error of a workbook with no value: the first sheet's own, else E201."""
    held = reader.held
    if not held:
        return NoTablesFound(
            f"{reader.path.name}: no balance sheet, profit and loss or cash flow values"
        ).with_context(sheets=top_lines(reader.skipped, 30))
    error = held[0].error
    if not isinstance(error, DocumentFailure):
        error = NoTablesFound(str(error)).with_context(sheets=[h.sheet for h in held])
    error.pages = tuple(h.as_dict() for h in held)
    return error


def _key(v: ExcelValue, scope: str) -> tuple[str, str, str]:
    return v.statement, v.scope or scope, v.period


def _not_repeated(
    reader: _Reader, sheet: Worksheet, found: list[ExcelValue], earlier: list[ExcelValue]
) -> list[ExcelValue]:
    """The table's values whose statement, scope and period no earlier one gave. The columns an
    earlier one gave are not read, so no figure is ever the sum of two sheets, and are named in
    `held` unless they print the same lines. Visible sheets are read before hidden ones."""
    given = {_key(v, reader.scope): v.sheet for v in earlier}
    keys = [_key(v, reader.scope) for v in found]
    kept = [v for v, key in zip(found, keys, strict=True) if key not in given]
    repeated = sorted(
        (key[2], given[key])
        for key in {key for key in keys if key in given}
        if _printed(found, key, reader.scope) != _printed(earlier, key, reader.scope)
    )
    if not repeated:
        return kept
    hidden = " (a hidden sheet)" if sheet.sheet_state != "visible" else ""
    periods = ", ".join(sorted({period for period, _ in repeated}))
    others = ", ".join(sorted({repr(name) for _, name in repeated}))
    error = Unreadable(
        f"{reader.where(sheet)}{hidden}: its {found[0].statement} for {periods} repeats sheet "
        f"{others}; those columns were not read. For another company or version, "
        "`fin ingest <company> <file> --sheets <name>,<name>` reads only the sheets named"
    )
    reader.held.append(HeldSheet(sheet.title, found[0].statement, error))
    return kept


def _printed(values: list[ExcelValue], key: tuple[str, str, str], scope: str) -> list[Any]:
    """The labels and figures of one statement, scope and period, nil lines left out."""
    lines = [(normalize_label(v.label), v.rupees) for v in values if _key(v, scope) == key]
    return sorted(line for line in lines if line[1])


def _which_unit(path: Path, missing: list[UnitNotDetected]) -> UnitNotDetected:
    """One E203 naming every statement sheet with no unit line, for a caller that gave no unit."""
    sheets = [str((exc.context or {})["sheet"]) for exc in missing]
    return UnitNotDetected(
        f"{path.name}: no unit line such as '(₹ in Lakhs)' above the header on sheets "
        f"{', '.join(repr(s) for s in sheets)}"
    ).with_context(sheets=sheets, seen=[exc.context for exc in missing])


def open_workbook(path: Path, *, data_only: bool) -> Workbook:
    if path.suffix.lower() in (".xls", ".csv"):
        return open_xls(path)
    try:
        with path.open("rb") as handle:
            if handle.read(8) == _OLE_SIGNATURE:
                raise FileEncrypted(f"{path.name}: the workbook is password protected")
        return load_workbook(path, data_only=data_only)
    except (OSError, zipfile.BadZipFile, InvalidFileException, KeyError, ValueError) as exc:
        raise FileUnreadable(f"{path.name}: not a readable .xlsx workbook ({exc})") from exc


def parse_number(value: Any, where: str) -> tuple[str, Decimal]:
    """A value cell as (raw text, Decimal). Text is read as a printed figure
    (`fin.extract.units.parse_figure`: "1,234.50", "(56.67)", a dash or "nil" for nil).
    Unreadable for anything else (`fin.unread`)."""
    if isinstance(value, bool):
        raise Unreadable(f"{where}: TRUE/FALSE where a number was expected")
    if isinstance(value, int | float):
        raw = repr(value) if isinstance(value, float) else str(value)
        return raw, Decimal(raw)
    text = str(value).strip()
    number = parse_figure(text)
    if number is None:
        raise Unreadable(f"{where}: {text!r} is not a number")
    return text, number


def _label_of(row: tuple[Any, ...], first_value_column: int) -> str:
    """A row's label: the first text cell left of the value columns that is more than numbering
    ("(a)", "I."), else the first text cell, or ''."""
    texts = [
        c.value.strip()
        for c in row[: first_value_column - 1]
        if isinstance(c.value, str) and c.value.strip()
    ]
    return next((t for t in texts if not _is_numbering(t)), texts[0] if texts else "")


def _is_numbering(text: str) -> bool:
    return normalize_label(f"{text} x") == "x" or not re.search(r"[^\W\d_]{2}", text)


def _sheet_values(reader: _Reader, sheet: Worksheet, formulas: Worksheet) -> list[list[ExcelValue]]:
    """The values of each table of one sheet. A sheet with none is held when the text above its
    figures names a statement (E202: no period header), and left out otherwise."""
    found, title = tables(sheet, formulas, reader.cal)
    if not found:
        statement = statement_in(" ".join(title).lower())
        figures = [c for row in sheet.iter_rows() for c in row if is_figure(c.value)]
        if statement and figures:
            error = PeriodsNotDetected(
                f"{reader.where(sheet)}: no header row with periods such as 31.03.2025 or FY25"
            ).with_context(sheet=sheet.title, lines=top_lines(title[1:]))
            reader.held.append(HeldSheet(sheet.title, statement, error))
        elif len(title) > 1 or figures:
            reader.skipped.append(sheet.title)
            if len(title) <= _A_COVER:
                reader.titles.append((sheet.title, " ".join(title[1:])))
        return []
    out = []
    if len(found[0].above) >= _A_TABLE and found[0].statement != NOTES:
        error = figures_above(found[0], reader.where(sheet))
        reader.held.append(HeldSheet(sheet.title, str(found[0].statement), error))
    for n, table in enumerate(found):
        before = found[n - 1].statement if n else None
        if table.statement == NOTES or (table.statement is None and before in (None, NOTES)):
            part = f" from row {table.top}" if n else ""
            if not n or has_figures(sheet, table):
                reader.skipped.append(f"{sheet.title}{part}")
            continue
        try:
            out.append(_table_values(reader, sheet, formulas, table))
        except UnitNotDetected as exc:
            reader.no_unit.append(exc)
        except PeriodsNotDetected as exc:
            exc.context = {"sheet": sheet.title, "lines": top_lines(table.title)} | (
                exc.context or {}
            )
            statement = str(table.statement or before)
            reader.held.append(HeldSheet(sheet.title, statement, exc))
    return out


def _table_values(
    reader: _Reader, sheet: Worksheet, formulas: Worksheet, table: Table
) -> list[ExcelValue]:
    """The values of one table. Raises E202 when its columns cannot be told, E203 when it names no
    unit and none was given."""
    where = reader.where(sheet)
    if table.statement is None:
        raise PeriodsNotDetected(
            f"{where} row {table.row}: a second header with other periods and no statement title "
            "above it; the rows from there were not read"
        )
    if not table.periods:
        raise PeriodsNotDetected(
            f"{where} row {table.row}: the header under {table.title[0]!r} names no period such as "
            "31.03.2025 or FY25; the rows from there were not read"
        )
    lines = list(sheet.iter_rows(min_row=table.row + 1, max_row=table.last))
    header = [str(c.value) for (c,) in sheet.iter_cols(min_row=table.row, max_row=table.row)]
    under = [str(c.value) for c in lines[0] if isinstance(c.value, str)] if lines else []
    unit = _unit(
        [[*table.title, *header, *under], table.sheet_title], reader.unit, where, table.row
    )
    columns = columns_of(sheet, table, reader.cal, reader.scope, where)
    provisional = [text for text in header if "provisional" in text.lower()]
    reader.titles.append((sheet.title, " ".join([*table.title, *provisional])))
    body = _Body(reader, sheet, formulas, table, columns, unit)
    found = body.values(lines)
    unnamed = []
    for column, header_text, figures, dated in unread_columns(sheet, table, reader.cal):
        if not dated:
            unnamed.append((column, figures))
            continue
        error = PeriodsNotDetected(
            f"{where} column {column}: its header {header_text!r} is not a period end (the last "
            f"day of a month); its {figures} figures were not read"
        ).with_context(sheet=sheet.title, column=column)
        cell = f"{column}{table.row}"
        reader.held.append(HeldSheet(sheet.title, table.statement, error, cell, header_text))
    if unnamed:
        columns_named = ", ".join(f"{column} ({figures} figures)" for column, figures in unnamed)
        blank = Unreadable(
            f"{where}: columns with no period header of their own (blank, or merged with the "
            f"column left of them) were not read: {columns_named}"
        )
        cell = f"{unnamed[0][0]}{table.row}"
        reader.held.append(HeldSheet(sheet.title, table.statement, blank, cell, ""))
    return found


@dataclass(frozen=True)
class _Body:
    """The rows under one table's header."""

    reader: _Reader
    sheet: Worksheet
    formulas: Worksheet
    table: Table
    columns: dict[int, Column]
    unit: tuple[str, str, bool]

    def values(self, lines: list[tuple[Any, ...]]) -> list[ExcelValue]:
        found: list[ExcelValue] = []
        above: list[dict[int, Decimal]] = []
        section = ""
        figured = [n for n, row in enumerate(lines) if any(map(self._holds_figure, row))]
        first, last = (figured[0], figured[-1]) if figured else (0, len(lines))
        for n, row in enumerate(lines):
            text = " ".join(str(c.value) for c in row if isinstance(c.value, str)).lower()
            if (n > last and _SIGNED.search(text)) or (
                n not in figured and _SIGNED_OFF.search(text)
            ):
                self.reader.titles.append((self.sheet.title, text))
                break
            label = _label_of(row, min(self.columns))
            filled = self._filled(row)
            if not filled:
                section = label or section
                continue
            if not label and n < first and all(_is_caption(c.value) for c in filled):
                continue
            numbers = self._numbers(filled)
            if not label and numbers:
                self._no_label(numbers, above)
                continue
            above.append({cell.column: number for cell, _, number in numbers})
            found.extend(self._value(*number, section, label) for number in numbers)
        return found

    def _holds_figure(self, cell: Any) -> bool:
        return cell.column in self.columns and (
            is_figure(cell.value) or no_saved_value(cell, self.formulas)
        )

    def _filled(self, row: tuple[Any, ...]) -> list[Any]:
        """The row's value-column cells that hold a value (an audit status such as "(Unaudited)"
        and the period cells of a repeated header are not one). A formula with no saved value is
        held."""
        cells = [row[column - 1] for column in self.columns if column <= len(row)]
        for cell in cells:
            if no_saved_value(cell, self.formulas):
                self._hold(
                    cell,
                    "formula has no saved value; open the file in Excel, save it and ingest it "
                    "again",
                )
        return [
            c
            for c in cells
            if c.value is not None
            and (text_of(c.value) or not isinstance(c.value, str))
            and parse_period(header_value(c), self.reader.cal) is None
        ]

    def _hold(self, cell: Any, why: str, raw: str = "") -> None:
        where = f"{self.reader.where(self.sheet)} cell {cell.coordinate}"
        self.reader.held.append(
            HeldSheet(
                self.sheet.title,
                str(self.table.statement),
                Unreadable(f"{where}: {why}"),
                cell.coordinate,
                raw,
            )
        )

    def _numbers(self, filled: list[Any]) -> list[tuple[Any, str, Decimal]]:
        """Each cell, its text and number; one that is not a number is held."""
        out = []
        for cell in filled:
            try:
                out.append((cell, *parse_number(cell.value, cell.coordinate)))
            except Unreadable as exc:
                self._hold(cell, str(exc).split(": ", 1)[1], str(cell.value))
        return out

    def _no_label(
        self, numbers: list[tuple[Any, str, Decimal]], above: list[dict[int, Decimal]]
    ) -> None:
        """Hold a row of figures with no label, unless it is the sum of the lines just above it."""
        rest = {cell.column: number for cell, _, number in numbers}
        for count, line in enumerate(reversed(above), start=1):
            rest = {c: left - line.get(c, Decimal(0)) for c, left in rest.items()}
            if all(abs(left) <= _ROUNDING * count for left in rest.values()):
                return
        cells = ", ".join(cell.coordinate for cell, _, _ in numbers)
        raw = " + ".join(text for _, text, _ in numbers)
        self._hold(numbers[0][0], f"a row of figures with no label ({cells}) was not read", raw)

    def _value(self, cell: Any, raw: str, number: Decimal, section: str, label: str) -> ExcelValue:
        column = self.columns[cell.column]
        unit_text, unit, unit_given = self.unit
        return ExcelValue(
            sheet=self.sheet.title,
            cell=cell.coordinate,
            statement=str(self.table.statement),
            scope=column.scope,
            section=section,
            label=label,
            raw=raw,
            unit_text=unit_text,
            unit=unit,
            period_end=column.end,
            period=column.period.label,
            months=column.period.months,
            rupees=to_rupees(number, unit),
            unit_given=unit_given,
        )


def _is_caption(value: Any) -> bool:
    """Whether a cell under a period cell only goes on with the header ("Rs.", "Amount")."""
    return isinstance(value, str) and (
        unit_in(value) is not None or not any(ch.isdigit() for ch in value)
    )


def _unit(
    places: list[list[str]], given_unit: str | None, where: str, header_row: int
) -> tuple[str, str, bool]:
    """(unit text, unit, whether it was given) of a table: the unit line in the first of `places`
    (the table's title and header, the sheet's title) that has one, a unit word before plain
    rupees; else `given_unit`. E203 when it has neither."""
    for texts in places:
        units = [(text.strip(), unit) for text in texts if (unit := unit_in(text))]
        if units:
            return *next((u for u in units if u[1] != "rupees"), units[0]), False
    if given_unit is None:
        raise UnitNotDetected(
            f"{where}: no unit line such as '(₹ in Lakhs)' above the header"
        ).with_context(
            sheet=where.split("sheet ", 1)[1].strip("'"),
            header_row=header_row,
            lines=top_lines(places[0]),
        )
    return "", given_unit, True

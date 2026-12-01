"""Writing the versioned databook (SPEC-22 item 13): `exports/<co>/databook/<run_id>/databook.xlsx`
and its `manifest.json`, in a folder of its own per run, so an earlier databook is never replaced.

Sheets: Summary (values only: the engagement, the unit, the data hash, the check counts and
adjusted EBITDA in both views), Statements (one row per figure with its evidence class and source),
then one sheet per `fin.diligence.analysis_tables` table marked `databook`, Checks last. A check
row that does not read 0 is filled red and bold. Every cell holds a value: `excel_book` turns
any text that would read as a formula into text. The manifest names the data hash (SHA-256 of
the sheets' rows, `fin.report.data.data_hash`), the run, the unit and the check counts.
"""

import io
import json
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from fin.audit.errors import DataFolderNotWritable
from fin.audit.logger import Run
from fin.config import Display
from fin.diligence.analysis_tables import BY_NAME
from fin.diligence.databook_data import collect
from fin.display import display_settings, excel_format
from fin.output import escape
from fin.paths import atomic_write, exports_dir
from fin.report.data import data_hash

PERCENT = "0.0%"
NOT_ZERO = PatternFill("solid", start_color="F4CCCC")
STATEMENT_COLUMNS = ("scope", "statement", "period", "line_no", "label", "shown", "account",
                     "class", "class_basis", "source")  # fmt: skip


def databook_folder(root: Path, company: str) -> Path:
    return exports_dir(root, company) / "databook"


def _bold_head(sheet: Worksheet, caption: str, columns: list[str]) -> None:
    sheet.append([caption])
    sheet.append(columns)
    for cell in (*sheet[1], *sheet[2]):
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A3"


def _table_sheet(book: Workbook, shown: dict[str, Any], unit: str, money_format: str) -> None:
    table, rows = BY_NAME[shown["name"]], shown["rows"]
    sheet = book.create_sheet(table.title)
    view = table.source.split("(")[0].split(" ")[0]
    rules = "".join(f"; rule {rule}" for rule in shown["rules"])
    _bold_head(
        sheet,
        f"{table.title} ({view}; money in {unit}; basis: {table.basis}{rules})",
        list(table.heads),
    )
    for row in rows:
        sheet.append([row[c] for c in table.heads])
        cells = dict(zip(table.heads, sheet[sheet.max_row], strict=True))
        for column in table.money:
            cells[column].number_format = money_format
        for column in table.ratios:
            cells[column].number_format = PERCENT
        if row.get("status") == "not 0":
            for cell in cells.values():
                cell.fill, cell.font = NOT_ZERO, Font(bold=True)
    if not rows:
        sheet.append(["no rows"])


def _statements_sheet(
    book: Workbook, data: dict[str, Any], unit: str, money_format: str
) -> list[dict[str, Any]]:
    """One row per statement figure with its evidence class; the rows, for the data hash."""
    sheet = book.create_sheet("Statements")
    _bold_head(
        sheet, f"Standard statements (fin statements; money in {unit})", list(STATEMENT_COLUMNS)
    )
    rows = []
    for line in data["statements"]["rows"]:
        evidence = data["classes"].get((line["account"], line["period"], line["scope"]), {})
        row = {**line, "class": evidence.get("class"), "class_basis": evidence.get("class_basis")}
        rows.append({c: row.get(c) for c in STATEMENT_COLUMNS})
        sheet.append(list(rows[-1].values()))
        if line.get("unit") == "rupees":
            sheet[sheet.max_row][5].number_format = money_format
    if data["statements"]["note"]:
        sheet.append([data["statements"]["note"]])
    return rows


def _summary_sheet(
    sheet: Worksheet, data: dict[str, Any], facts: list[tuple[str, Any]], money_format: str
) -> None:
    sheet.append([f"Databook of {data['company']}"])
    sheet["A1"].font = Font(bold=True)
    for key, value in facts:
        sheet.append([key, value])
    for line in data["rules"]:
        sheet.append(["Rule", line])
    sheet.append([])
    columns = [
        "scope",
        "period",
        "reported_ebitda",
        "adjusted_ebitda",
        "investor_ebitda",
        "seller_ebitda",
        "class",
    ]
    sheet.append(
        [
            "Scope",
            "Period",
            "Reported EBITDA",
            "Adjusted EBITDA, both views",
            "Investor view",
            "Seller view",
            "Class",
        ]
    )
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)
    ebitda = next(t["rows"] for t in data["tables"] if t["name"] == "adjusted_ebitda")
    for row in ebitda:
        sheet.append([row[c] for c in columns])
        for cell in sheet[sheet.max_row][2:6]:
            cell.number_format = money_format
    sheet.column_dimensions["A"].width = 32


def write_databook(run: Run, company: str) -> dict[str, Any]:
    """Write this run's databook and manifest; returns the manifest (paths relative to the data
    folder). E873 without an engagement (`collect`); E003 when the folder exists or cannot be
    written."""
    display: Display = display_settings(run.root, company)
    data = collect(run, company, display)
    money_format = excel_format(display)
    book = Workbook()
    book.remove(book.worksheets[0])
    summary = book.create_sheet("Summary")
    statements = _statements_sheet(book, data, display.unit_label, money_format)
    for table in data["tables"]:
        _table_sheet(book, table, display.unit_label, money_format)
    digest = data_hash(
        {"engagement": data["engagement"], "tables": data["tables"], "statements": statements}
    )
    counts = data["checks"]
    facts = [
        ("Engagement", data["engagement"]["engagement_id"]),
        ("Run", run.run_id),
        ("Money in", display.unit_label),
        ("Data hash", digest),
        ("Checks not 0", counts["not_zero"]),
        ("Checks not computed", counts["not_computed"]),
    ]
    _summary_sheet(summary, data, facts, money_format)
    folder = databook_folder(run.root, company) / run.run_id
    path, manifest_path = folder / "databook.xlsx", folder / "manifest.json"
    manifest = {
        "company": company,
        "run_id": run.run_id,
        "engagement_id": data["engagement"]["engagement_id"],
        "unit": display.unit_label,
        "data_hash": digest,
        "checks_not_zero": counts["not_zero"],
        "checks_not_zero_rows": counts["not_zero_rows"],
        "checks_not_computed": counts["not_computed"],
        "sheets": book.sheetnames,
        "databook": path.relative_to(run.root).as_posix(),
    }
    buffer = io.BytesIO()
    escape.excel_book(book).save(buffer)
    try:
        folder.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot make {folder}: {exc}").with_context(
            folder=str(folder)
        ) from exc
    atomic_write(manifest_path, json.dumps(manifest, indent=1, ensure_ascii=False) + "\n")
    atomic_write(path, buffer.getvalue())
    run.event("databook", f"{manifest['databook']}: data hash {digest}")
    return manifest

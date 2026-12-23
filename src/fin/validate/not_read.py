"""What fin did not read as filed in a document, as findings (check `not_read`), so the user sees it
and decides: accept the document as loaded, or have Claude fix it (`fin.findings`). Every check of
the document finds them again from what is stored, so an accepted one stays accepted.

- each entry of `documents.unread_pages`: a statement page or sheet fin did not read, a value
  cell that is not a number or a formula with no saved value (`fin.extract.excel`), a figure too
  large to store (`fin.ingest_read.in_range`);
- figures loaded as printed because no unit is stated (`fin.ingest_read.NOT_STATED`): give the unit
  with `fin ingest --force --unit`;
- a unit line in another currency: the figures are stored as printed, never converted.
"""

import json
from typing import Any

import duckdb

from fin.extract.units import other_currency
from fin.ingest_read import NOT_STATED_TEXT

CHECK = "not_read"


def _where(entry: dict[str, Any]) -> str:
    if entry.get("sheet") is None:
        return f"page {entry.get('page')}"
    return f"{entry['sheet']}!{entry['cell']}" if entry.get("cell") else f"sheet {entry['sheet']}"


def _unread(entry: dict[str, Any]) -> tuple[str, str]:
    """(finding, message) of one unread entry."""
    kind = "cell_not_read" if entry.get("cell") else "page_not_read"
    code = f"{entry['code']} " if entry.get("code") else ""
    return kind, f"{code}{entry['reason']}"


def not_read_findings(
    con: duckdb.DuckDBPyConnection, doc_id: int, file_name: str
) -> list[dict[str, Any]]:
    """The `not_read` findings of the document (see the module docstring)."""
    row = con.execute("SELECT unread_pages FROM documents WHERE doc_id = ?", [doc_id]).fetchone()
    base = {"doc_id": doc_id, "file_name": file_name, "check_name": CHECK}
    out = []
    for entry in json.loads(row[0]) if row and row[0] else []:
        finding, message = _unread(entry)
        where = _where(entry)
        out.append(
            base
            | {"finding": finding, "statement": entry.get("statement"), "label": where,
               "fin_printed": entry.get("raw"), "fin_source": where, "message": message}
        )  # fmt: skip
    units = con.execute(
        "SELECT raw_unit, statement, string_agg(DISTINCT coalesce(sheet, 'page ' || page), ', ' "
        "ORDER BY coalesce(sheet, 'page ' || page)) FROM raw_values WHERE doc_id = ? "
        "GROUP BY raw_unit, statement ORDER BY statement, raw_unit",
        [doc_id],
    ).fetchall()
    for unit, statement, where in units:
        if unit == NOT_STATED_TEXT:
            finding = "unit_not_stated"
            why = (
                "no unit line fin can read, so its figures are loaded as printed, in rupees; give "
                f"the unit with `fin ingest <company> {file_name} --force --unit <unit>`"
            )
        elif (currency := other_currency(unit)) is not None:
            finding = "other_currency"
            why = f"the unit line {unit!r} names {currency}: figures stored as printed, not rupees"
        else:
            continue
        out.append(
            base
            | {"finding": finding, "statement": statement, "label": where, "fin_printed": unit,
               "fin_source": where, "message": f"{file_name} {statement} ({where}): {why}"}
        )  # fmt: skip
    return out

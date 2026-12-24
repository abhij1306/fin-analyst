"""One overlap rule for the source files that add up: registers (each year, unit or part in its own
file), bank statements (each account and period) and GST returns (each month). A file loads beside
the others of its kind unless it has their data again.

A file has another's data again when they share an invoice number (sales; purchases with the
vendor) and their dates run into each other, a bank transaction (account, date, amounts and
balance), or a return month or supplier document. Nothing is guessed about which counts: the new
file is held with a `source_overlap` finding until the user says (`record_overlaps`). It takes the
place of a held copy it covers, which is in no figure (`covered`), and a GST file that of the months
it covers, as a trial balance of a period replaces the earlier one
(`fin.diligence.loading.supersede`)."""

from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.findings import record

CHECK = "source_overlap"
ASKED = ("registers", "bank")
REGISTERS = """
SELECT DISTINCT file_id, kind AS part, invoice_date AS day,
    concat_ws('|', CASE WHEN kind = 'purchase' THEN vendor END, lower(trim(invoice_no))) AS item
FROM register_lines"""
BANK = """
SELECT DISTINCT file_id, concat_ws('|', bank, account, currency) AS part, txn_date AS day,
    concat_ws('|', txn_date, debit, credit, balance) AS item
FROM bank_lines"""
RETURNS = """
SELECT DISTINCT file_id, return_type AS part, month AS day, month::VARCHAR AS item
FROM gst_returns"""
DOCUMENTS = """
SELECT DISTINCT file_id, '' AS part, invoice_date AS day,
    concat_ws('|', vendor, lower(document_type), lower(trim(invoice_no))) AS item
FROM gstr2b_lines"""
ITEMS = {
    "registers": (REGISTERS, "invoices"),
    "bank": (BANK, "transactions"),
    "gstr1": (RETURNS, "months"),
    "gstr3b": (RETURNS, "months"),
    "gstr2b": (DOCUMENTS, "supplier documents"),
}
SHARED = """
WITH items AS ({items}),
spans AS (SELECT file_id, part, min(day) AS first, max(day) AS last FROM items GROUP BY ALL),
shared AS (
    SELECT o.file_id, count(DISTINCT (o.part, o.item)) AS again
    FROM items o
    JOIN items n ON n.file_id = $file_id AND n.part = o.part AND n.item = o.item
    JOIN spans so ON so.file_id = o.file_id AND so.part = o.part
    JOIN spans sn ON sn.file_id = n.file_id AND sn.part = n.part
    WHERE so.first <= sn.last AND sn.first <= so.last
    GROUP BY o.file_id
)
SELECT f.file_id, f.file_name, f.status, f.period_start, f.period_end, s.again,
    (SELECT count(DISTINCT (part, item)) FROM items i WHERE i.file_id = f.file_id) AS total
FROM source_files f JOIN shared s USING (file_id)
WHERE f.file_id <> $file_id AND f.sha256 <> $sha256 AND f.kind = $kind
    AND f.engagement_id = $engagement_id AND f.status IN ('loaded', 'held')
ORDER BY f.file_id
"""


def _shared(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> list[dict[str, Any]]:
    """The loaded and held files of the kind whose data `file` has again, wholly or in part
    (never another reading of its own bytes)."""
    if file["kind"] not in ITEMS:
        return []
    result = con.execute(
        SHARED.format(items=ITEMS[file["kind"]][0]),
        {k: file[k] for k in ("file_id", "sha256", "kind", "engagement_id")},
    )
    names = [c[0] for c in result.description or []]
    return [dict(zip(names, row, strict=True)) for row in result.fetchall()]


def covered(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> list[int]:
    """The held registers or bank statements all of whose data `file` has: it takes their place."""
    if file["kind"] not in ASKED:
        return []
    others = _shared(con, file)
    return [o["file_id"] for o in others if o["status"] == "held" and o["again"] == o["total"]]


def _taken_over(file: dict[str, Any], other: dict[str, Any]) -> bool:
    """A GST file of months `file` covers, which it replaces (`fin.diligence.loading.supersede`)."""
    within = file["period_start"] <= other["period_start"] <= other["period_end"]
    return file["kind"] not in ASKED and within and other["period_end"] <= file["period_end"]


def record_overlaps(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, file: dict[str, Any]
) -> list[str]:
    """Record a finding for each loaded file whose data `file` has again (one no longer found is
    resolved); the lines to show."""
    if file["kind"] not in ITEMS:
        return []
    what, name, file_id = ITEMS[file["kind"]][1], file["file_name"], file["file_id"]
    rows = [
        {
            "file_name": name,
            "check_name": CHECK,
            "finding": "in_two_files",
            "statement": file["kind"],
            "period": file["period"],
            "label": f"file_id {o['file_id']}",
            "other_file": o["file_name"],
            "message": (
                f"{name}: {o['again']} of the {o['total']} {what} of the loaded "
                f"{o['file_name']} (file_id {o['file_id']}, {o['period_start']} to "
                f"{o['period_end']}) are in it too, so both would count them. Ask the user: it "
                f"replaces that file (fin document delete-source {company} {o['file_id']}; this "
                "one then loads), both count (fin findings accept), or it is not needed (fin "
                f"document delete-source {company} {file_id})"
            ),
        }
        for o in _shared(con, file)
        if o["status"] == "loaded" and not _taken_over(file, o)
    ]
    where = f"file_id = ? AND check_name = '{CHECK}'"
    record(run, company, con, rows, where, [file_id], file_id)
    return [f"finding: {row['message']}" for row in rows]

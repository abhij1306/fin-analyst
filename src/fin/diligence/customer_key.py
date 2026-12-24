"""`fin customers key <co>`: the local list of which customer each token stands for, so the user can
decide merges and read a table of tokens. It is written to `exports/<company>/customer_key.xlsx` in
the data folder for the user to open; fin prints its path, never a name."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from fin.audit.errors import ExportFileError
from fin.audit.logger import Run
from fin.diligence.engagement import company_database
from fin.output import escape
from fin.paths import exports_dir

HEADS = ("Token", "Name", "Id in the register", "Sales lines", "Merge into", "Its name", "Reason",
         "Merge status")  # fmt: skip
WIDTHS = (12, 44, 22, 12, 12, 44, 34, 14)
ROWS = """
WITH sales AS (
    SELECT customer, count(*) AS lines,
        string_agg(DISTINCT trim(customer_id), ', ' ORDER BY trim(customer_id)) AS ids
    FROM register_lines_current WHERE kind = 'sales' GROUP BY customer
)
SELECT c.customer, n.real_value, s.ids, coalesce(s.lines, 0), m.into_customer, i.real_value,
    m.reason, m.status
FROM customers c
LEFT JOIN mask_values n ON n.token = c.customer
LEFT JOIN sales s USING (customer)
LEFT JOIN customer_merges m USING (customer)
LEFT JOIN mask_values i ON i.token = m.into_customer
ORDER BY coalesce(m.into_customer, c.customer), m.into_customer IS NOT NULL, c.customer
"""


def write(run: Run, company: str) -> Path:
    """Write the workbook, a customer above those proposed to be merged into it. E859 when the file
    cannot be written (Excel may have it open)."""
    with company_database(run, company) as con:
        rows = con.execute(ROWS).fetchall()
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.title = "Customers"
    for values in (HEADS, *rows):
        sheet.append(values)
    for at, width in enumerate(WIDTHS, start=1):
        sheet.cell(1, at).font = Font(bold=True)
        sheet.column_dimensions[get_column_letter(at)].width = width
    sheet.freeze_panes = "A2"
    path = exports_dir(run.root, company) / "customer_key.xlsx"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        escape.excel_book(book).save(path)
    except OSError as exc:
        raise ExportFileError(f"cannot write {path}: {exc.strerror}; close it in Excel") from exc
    run.event("customers key", f"{company}: {len(rows)} customers written to {path}")
    return path

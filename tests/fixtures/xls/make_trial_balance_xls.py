"""Writes tests/fixtures/xls/trial_balance.xls, a small synthetic Tally trial balance as Tally.ERP 9
exports it (.xls), run by hand:
`uv run --no-project --with xlwt python tests/fixtures/xls/make_trial_balance_xls.py`
(xlwt is not a dependency of fin: it only writes this file). Its groups are bold, its ledgers
indented, and each closing balance has its side in the number format only."""

from pathlib import Path

import xlwt

book = xlwt.Workbook(encoding="utf-8")
sheet = book.add_sheet("Trial Balance")
for row, text in enumerate(
    ("Acme Synthetic Private Limited", "Trial Balance (Rs. in Rupees)", "1-Apr-24 to 31-Mar-25")
):
    sheet.write(row, 0, text)
sheet.write(3, 0, "Particulars")
sheet.write(3, 1, "Closing")
sheet.write(4, 1, "Balance")
LINES = [
    ("Capital Account", 0, 500000, "Cr", True),
    ("Share Capital", 1, 500000, "Cr", False),
    ("Current Assets", 0, 620000, "Dr", True),
    ("Cash", 1, 620000, "Dr", False),
    ("Sales Accounts", 0, 120000, "Cr", True),
    ("Software Sales", 1, 120000, "Cr", False),
]
for row, (name, level, value, side, group) in enumerate(LINES, start=5):
    style = f"font: bold {'on' if group else 'off'}; align: indent {level}"
    sheet.write(row, 0, name, xlwt.easyxf(style))
    sheet.write(row, 1, value, xlwt.easyxf(num_format_str=f'#,##0.00" {side}"'))
book.save(str(Path(__file__).parent / "trial_balance.xls"))

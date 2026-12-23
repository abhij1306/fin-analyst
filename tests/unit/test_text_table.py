"""Text exports read as tables, and what an E807 prints of an export's top rows."""

from pathlib import Path

import pytest
from openpyxl import Workbook

from fin.extract.shown import top_rows
from fin.extract.text_table import read_rows


@pytest.mark.parametrize(
    ("text", "rows"),
    [
        ("Ledger\tAmount\nCash\t1,00,000.00\nBank\t2,50,00,000.00\n", 2),
        ('Ledger,Amount\nCash,"1,00,000.00"\nBank,"2,50,00,000.00"\n', 2),
    ],
)
def test_grouped_amounts_do_not_choose_the_separator(tmp_path: Path, text: str, rows: int) -> None:
    path = tmp_path / "tb.txt"
    path.write_text(text, encoding="utf-8")

    found = read_rows(path)

    assert [len(cells) for cells in found] == [2] * (rows + 1)
    assert found[1] == ["Cash", "1,00,000.00"]


def test_a_line_of_data_is_never_printed_as_the_header() -> None:
    sheet = Workbook().worksheets[0]
    sheet.append(["Payroll", "as at", "31-03-2025"])
    sheet.append(["Name", "Code", "Department", None, "Salary"])
    sheet.append(["Asha Rao", "E1", "Sales", "Pune", 100000])
    sheet.append(["Ravi Iyer", "E2", "Sales", "Pune", "to confirm"])

    said = " ".join(top_rows(sheet))

    assert "Department" in said
    assert "Asha" not in said
    assert "Ravi" not in said

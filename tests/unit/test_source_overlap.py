"""Files that add up (`fin.diligence.overlap`): every year's register stays loaded, and a file that
has a loaded one's data again is held until the user says which counts."""

from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence.bank import ingest_bank
from fin.diligence.remove import delete_source
from fin.diligence.sources import ingest_source
from fin.findings import accept
from tests.bank_fixtures import DEFAULT_ROWS, write_statement
from tests.engagement_root import engagement_folder
from tests.gst_fixtures import GSTR1, GSTR1_HEADER, write_return
from tests.helpers import rows
from tests.register_fixtures import sales_line, write_registers
from tests.tally_fixtures import CUSTOMERS

STATUS = "SELECT status FROM source_files ORDER BY file_id"
OVERLAPS = "SELECT status FROM findings WHERE check_name = 'source_overlap'"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_folder(tmp_path_factory.mktemp("template"))


def load(root: Path, path: Path, kind: str = "registers") -> list[str]:
    run, config = Run("ingest", {}, root), load_config(root)
    if kind == "bank":
        return ingest_bank(run, config, "acme", path, None).lines
    return ingest_source(run, config, "acme", path, kind, None).lines


def last_year(path: Path) -> Path:
    """The year before's register: the same invoice numbers, started again."""
    book = load_workbook(write_registers(path))
    for sheet, column in ((book.worksheets[0], "I"), (book.worksheets[1], "F")):
        for row in range(2, sheet.max_row):
            sheet[f"{column}{row}"] = date(2023, 6, row)
    book.save(path)
    return path


def both_registers(root: Path, tmp_path: Path) -> str:
    load(root, write_registers(tmp_path / "a.xlsx"))
    more = [sales_line(4, CUSTOMERS[0], 5000)]
    return " ".join(load(root, write_registers(tmp_path / "b.xlsx", sales_extra=more)))


def test_every_year_s_register_stays_loaded(root: Path, tmp_path: Path) -> None:
    load(root, last_year(tmp_path / "fy24.xlsx"))
    load(root, write_registers(tmp_path / "fy25.xlsx"))

    assert rows(root, "SELECT period, status FROM source_files ORDER BY file_id") == [
        ("FY24", "loaded"), ("FY25", "loaded")
    ]  # fmt: skip


def test_a_register_with_a_loaded_one_s_invoices_is_held_and_asked_about(
    root: Path, tmp_path: Path
) -> None:
    lines = both_registers(root, tmp_path)

    assert "5 of the 5 invoices of the loaded a.xlsx (file_id 1" in lines
    assert "fin document delete-source acme 1" in lines
    assert rows(root, STATUS) == [("loaded",), ("held",)]


def test_removing_the_replaced_register_loads_the_held_one(root: Path, tmp_path: Path) -> None:
    both_registers(root, tmp_path)
    said = delete_source(Run("document", {}, root), "acme", 1)

    assert "no longer held, loaded: file_id 2" in " ".join(said)
    assert rows(root, STATUS) == [("loaded",)]


def test_accepting_the_overlap_counts_both(root: Path, tmp_path: Path) -> None:
    both_registers(root, tmp_path)
    [(finding,)] = rows(root, "SELECT finding_id FROM findings WHERE status = 'open'")
    accept(Run("findings", {}, root), "acme", [finding])

    assert rows(root, STATUS) == [("loaded",), ("loaded",)]
    assert rows(root, OVERLAPS) == [("accepted",)]


def test_a_newer_copy_replaces_a_held_one_without_asking(root: Path, tmp_path: Path) -> None:
    unread = sales_line(4, CUSTOMERS[0], 5000, Quantity="two")
    load(root, write_registers(tmp_path / "a.xlsx", sales_extra=[unread]))
    fixed = sales_line(4, CUSTOMERS[0], 5000)
    lines = load(root, write_registers(tmp_path / "b.xlsx", sales_extra=[fixed]))

    assert "supersedes file_id 1" in lines[0]
    assert rows(root, STATUS) == [("superseded",), ("loaded",)]


def test_a_statement_with_a_loaded_one_s_transactions_is_held(root: Path, tmp_path: Path) -> None:
    load(root, write_statement(tmp_path / "apr.xlsx"), "bank")
    again = write_statement(tmp_path / "apr2.xlsx", rows=DEFAULT_ROWS, closing=1)
    other = write_statement(tmp_path / "may.xlsx", month=5, last_day=31, account="998877665544")

    assert "transactions of the loaded apr.xlsx" in " ".join(load(root, again, "bank"))
    load(root, other, "bank")
    assert rows(root, STATUS) == [("loaded",), ("held",), ("loaded",)]


def gst(root: Path, folder: Path, name: str, months: slice, period: str) -> str:
    path = write_return(folder / f"{name}.xlsx", "GSTR-1", GSTR1_HEADER, GSTR1[months], period)
    return " ".join(load(root, path, "gst"))


def test_monthly_returns_add_up_and_the_year_s_file_replaces_them(
    root: Path, tmp_path: Path
) -> None:
    gst(root, tmp_path, "apr", slice(0, 1), "1-Apr-2024 to 30-Apr-2024")
    gst(root, tmp_path, "may", slice(1, 2), "1-May-2024 to 31-May-2024")
    assert rows(root, STATUS) == [("loaded",), ("loaded",)]

    gst(root, tmp_path, "year", slice(0, 3), "1-Apr-2024 to 31-Mar-2025")
    assert rows(root, STATUS) == [("superseded",), ("superseded",), ("loaded",)]


def test_a_return_that_shares_some_months_of_a_loaded_one_is_held(
    root: Path, tmp_path: Path
) -> None:
    gst(root, tmp_path, "early", slice(0, 2), "1-Apr-2024 to 31-May-2024")
    said = gst(root, tmp_path, "late", slice(1, 3), "1-May-2024 to 30-Jun-2024")

    assert "1 of the 2 months of the loaded early.xlsx" in said
    assert rows(root, STATUS) == [("loaded",), ("held",)]

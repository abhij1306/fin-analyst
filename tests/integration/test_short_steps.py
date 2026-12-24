"""The steps a deal needs, each once: one command drafts, confirms or reloads every waiting file,
and what fin was told about a file is kept with it."""

import csv
import json
from pathlib import Path

import pytest
from openpyxl import Workbook

from fin.db.schema import ensure_database
from fin.paths import company_db_path
from tests.engagement_root import open_engagement
from tests.helpers import fin, fin_output, rows_in
from tests.payroll_fixtures import EMPLOYEES
from tests.register_fixtures import write_registers
from tests.tally_fixtures import write_trial_balance


@pytest.fixture
def root(init_root: Path) -> Path:
    ensure_database(company_db_path(init_root, "acme"), "company")
    open_engagement(init_root)
    return init_root


def staff(path: Path, title: str = "", columns: tuple[str, ...] = ()) -> Path:
    """A payroll export no shipped profile reads; without `title` it states no date."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    if title:
        sheet.append([title])
    sheet.append(
        ["Employee Code", "Employee Name", "Date of Joining", *(columns or ("Annual Gross",))]
    )
    for code, name, *_, gross, _ctc in EMPLOYEES:
        sheet.append([code, name, "01-Apr-2019", gross])
    book.save(path)
    return path


def test_one_command_drafts_a_profile_for_every_waiting_file(root: Path) -> None:
    folder = root / "room"
    folder.mkdir()
    staff(folder / "Payroll Mar25.xlsx", "Staff list as on 31-Mar-2025")
    first = fin("ingest", "acme", str(folder)).output
    assert "fin profile propose acme" in first

    shown = fin_output("profile", "propose", "acme")
    assert "#1 Payroll Mar25.xlsx: payroll, profile payroll_mar25" in shown
    assert "nothing loaded" in shown
    confirmed = fin_output("profile", "confirm", "1-1")
    assert "confirmed" in confirmed

    loaded = fin_output("ingest", "acme")
    assert "the column 'annual gross' says annual" in " ".join(loaded.split()).lower()
    assert rows_in(root, "acme", "SELECT kind, status FROM source_files") == [("payroll", "loaded")]


def test_a_date_the_user_gave_is_kept_for_the_folder_load(root: Path) -> None:
    folder = root / "room"
    folder.mkdir()
    file = staff(folder / "Payroll Mar25.xlsx")
    fin("ingest", "acme", str(folder))
    assert fin("profile", "propose", "acme", "--as-on", "2025-03-31").exit_code == 2
    fin_output("profile", "propose", "acme", str(file), "--as-on", "2025-03-31")
    fin_output("profile", "confirm", "1", "1-1")

    loaded = fin("ingest", "acme")

    assert loaded.exit_code == 0, loaded.output
    assert rows_in(root, "acme", "SELECT status, period FROM source_files") == [("loaded", "FY25")]


def test_one_unit_answer_loads_every_file_held_for_it(root: Path, tmp_path: Path) -> None:
    folder = root / "room"
    folder.mkdir()
    write_trial_balance(folder / "tb.xlsx", unit="")
    fin("ingest", "acme", str(folder))
    held = "SELECT status FROM source_files WHERE status <> 'superseded'"
    assert rows_in(root, "acme", held) == [("held",)]

    fin_output("ingest", "acme", "--unit", "rupees")

    assert rows_in(root, "acme", held) == [("loaded",)]


def test_a_held_file_that_changed_waits_for_a_new_reading(root: Path) -> None:
    folder = root / "room"
    folder.mkdir()
    path = write_trial_balance(folder / "tb.xlsx", unit="")
    fin("ingest", "acme", str(folder))
    path.write_bytes(path.read_bytes() + b" ")

    said = " ".join(fin("ingest", "acme", "--unit", "rupees").output.split())

    assert "changed or moved since, so `fin ingest acme` first: tb.xlsx" in said
    held = "SELECT status FROM source_files"
    assert rows_in(root, "acme", held) == [("held",)]


def test_a_file_loaded_on_its_own_is_named_when_its_unit_is_given(
    root: Path, tmp_path: Path
) -> None:
    path = write_trial_balance(tmp_path / "tb.xlsx", unit="")
    fin("ingest", "acme", str(path), "--kind", "trial_balance")

    said = " ".join(fin("ingest", "acme", "--unit", "rupees").output.split())

    assert "give the path, --kind and --unit: tb.xlsx" in said


def test_sectors_come_from_the_customer_master(root: Path, tmp_path: Path) -> None:
    fin_output("ingest", "acme", str(write_registers(tmp_path / "reg.xlsx")), "--kind", "registers")
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["Customer Code", "Customer Name", "Industry"])
    for n in range(1, 9):
        sheet.append([100 + n, f"Name {n}", "Retail"])
    sheet.append([101, "Name 1", "Banking"])
    sheet.append([102, "Name 2", "Unmapped"])
    path = tmp_path / "Customer Master.xlsx"
    book.save(path)
    fin_output("ingest", "acme", str(path), "--kind", "table")

    assert "--from-master" in fin_output("map", "customers", "acme")
    fin_output("map", "customers", "acme", "--from-master")

    sectors = rows_in(root, "acme", "SELECT DISTINCT sector, status FROM customers "
                      "WHERE sector IS NOT NULL")  # fmt: skip
    assert sectors == [("Retail", "proposed")]
    of_two = "SELECT DISTINCT c.sector FROM customers c JOIN register_lines r USING (customer) "
    assert rows_in(root, "acme", f"{of_two} WHERE r.customer_id = '101'") == [(None,)]


def test_a_disclosure_load_says_what_it_cannot_compare_and_the_page_it_takes(
    root: Path, tmp_path: Path
) -> None:
    notes = tmp_path / "notes.pdf"
    notes.write_bytes(b"%PDF-1.4 synthetic")

    def reading(page: str) -> str:
        path = tmp_path / "reading.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(["kind", "period", "nature", "page", "counterparty", "amount"])
            out.writerow(["related_party_transaction", "FY25", "Rent", page, "A Person", "500"])
        return str(path)

    load = ("disclosures", "load", "acme", str(notes), "--reading")
    refused = fin_output(*load, reading("Note 27"), code=2)
    assert "page 'Note 27' is not a page number from 1 (12), or in a workbook a cell" in refused
    assert "have no `books` value" in fin_output(*load, reading("27"))


def test_accepting_a_kind_needs_no_file(root: Path, tmp_path: Path) -> None:
    fin("ingest", "acme", str(write_trial_balance(tmp_path / "tb.xlsx", plant=True)), "--kind",
        "trial_balance")  # fmt: skip
    fin_output("findings", "accept", "acme", "--kind", "group_not_sum_of_ledgers")

    assert json.loads(fin("findings", "list", "acme", "--json").stdout)[0]["status"] == "accepted"

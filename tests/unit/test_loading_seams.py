"""The loading seams (loading audit, 2026-12-01):
a check writes nothing anywhere, a company starts with any source, a source file or operating
figures load made by mistake can be removed, `fin delete` covers every store, and two documents
that state an operating figure differently give a finding."""

from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from fin.actor import USER
from fin.audit.errors import ProfileUnknown
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.delete import SHARED, delete_company
from fin.diligence.remove import DERIVED, OWN_FILE_IDS, SOURCE_FILE_TABLES
from fin.paths import audit_db_path, company_db_path, dictionary_db_path, notes_dir, view_dir
from fin.playbook.entries import NewEntry
from fin.playbook.store import load as load_playbook
from fin.services import profiles
from fin.services.playbook import add_entry
from tests.engagement_root import engagement_root
from tests.helpers import fin_output
from tests.tally_fixtures import write_trial_balance

COLUMNS = "scope,period_end,period_months,item,measure,unit_of_measure,value_as_printed,source"


def one(path: Path, sql: str) -> Any:
    with connect(path) as con:
        row = con.execute(sql).fetchone()
    return row[0] if row else None


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    found = engagement_root(tmp_path)
    monkeypatch.setenv("FIN_DATA_DIR", str(found))
    return found


def test_a_check_writes_no_audit_rows_and_remembers_no_profile(root: Path, tmp_path: Path) -> None:
    export = str(write_trial_balance(tmp_path / "tb.xlsx", plant=True))
    fin_output("ingest", "acme", export, "--kind", "trial_balance", "--check")
    assert one(audit_db_path(root), "SELECT count(*) FROM findings") == 0
    assert one(dictionary_db_path(root), "SELECT count(*) FROM column_profiles") == 0

    fin_output("ingest", "acme", export, "--kind", "trial_balance")
    assert one(audit_db_path(root), "SELECT count(*) FROM findings") > 0
    assert one(dictionary_db_path(root), "SELECT count(*) FROM column_profiles") == 1


def test_an_engagement_opens_on_a_company_with_nothing_loaded(root: Path) -> None:
    fin_output("engagement", "open", "beta", "--periods", "FY25")
    assert one(company_db_path(root, "beta"), "SELECT periods FROM engagement") == "FY25"


def test_a_source_file_loaded_by_mistake_is_removed_and_its_predecessor_is_current(
    root: Path, tmp_path: Path
) -> None:
    db = company_db_path(root, "acme")
    fin_output(
        "ingest", "acme", str(write_trial_balance(tmp_path / "a.xlsx")), "--kind", "trial_balance"
    )
    wrong = write_trial_balance(tmp_path / "b.xlsx", plant=True)
    fin_output("ingest", "acme", str(wrong), "--kind", "trial_balance")
    assert one(db, "SELECT status FROM source_files WHERE file_id = 1") == "superseded"

    out = fin_output("document", "delete-source", "acme", "2")

    assert "current again (it had superseded them): a.xlsx (file_id 1)" in out
    assert one(db, "SELECT list(file_id || status) FROM source_files") == ["1loaded"]
    assert one(db, "SELECT count(*) FROM trial_balance WHERE file_id = 2") == 0
    assert one(db, "SELECT count(*) FROM findings WHERE file_id = 2") == 0
    backup = one(audit_db_path(root), "SELECT backup_path FROM deletions")
    assert (root / backup / "companies" / "acme.duckdb").is_file()
    assert "file_id 1" in fin_output("document", "sources", "acme")


def test_every_table_with_a_source_file_id_is_removed_or_kept_by_name(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con:
        tables = {
            t
            for (t,) in con.execute(
                "SELECT c.table_name FROM information_schema.columns c "
                "JOIN information_schema.tables t USING (table_name) "
                "WHERE c.column_name = 'file_id' AND t.table_type = 'BASE TABLE'"
            ).fetchall()
        }
    listed = {*SOURCE_FILE_TABLES, *DERIVED, *OWN_FILE_IDS, "source_files", "findings"}
    assert tables == listed


def test_profile_show_takes_the_sha256_a_loaded_file_recorded(root: Path, tmp_path: Path) -> None:
    fin_output(
        "ingest", "acme", str(write_trial_balance(tmp_path / "a.xlsx")), "--kind", "trial_balance"
    )
    sha = one(company_db_path(root, "acme"), "SELECT profile_sha256 FROM source_files")
    assert 'kind = "trial_balance"' in fin_output("profile", "show", sha)


def test_profile_show_takes_only_a_sha256_fin_stored(root: Path) -> None:
    shipped = profiles.show(root, "tally_trial_balance")["sha256"]

    with pytest.raises(ProfileUnknown) as error:
        profiles.show(root, shipped)

    assert error.value.code == "E107"


def _reading(path: Path, value: str) -> Path:
    line = f'standalone,2025-03-31,12,Unit 1,production,MT,"{value}",Production!E5'
    path.write_text(f"{COLUMNS}\n{line}\n", encoding="utf-8")
    return path


@pytest.mark.timeout(240)
def test_two_documents_that_differ_give_a_finding_and_a_load_can_be_deleted(
    root: Path, tmp_path: Path
) -> None:
    fin_output("measure", "propose", "production", "--unit", "MT", "--label", "Production",
        "--description", "Tonnes produced")  # fmt: skip
    fin_output("measure", "confirm", "production")
    first, second = tmp_path / "mis.pdf", tmp_path / "plant.pdf"
    first.write_bytes(b"first document")
    second.write_bytes(b"second document")
    db = company_db_path(root, "acme")
    fin_output(
        "figures", "load", "acme", str(_reading(tmp_path / "r1.csv", "6,100")), "--from", str(first)
    )
    second_reading = str(_reading(tmp_path / "r2.csv", "6,200"))
    out = fin_output("figures", "load", "acme", second_reading, "--from", str(second))

    assert "1 operating figures differ between documents" in out
    opened = (
        "SELECT count(*) FROM findings WHERE check_name = 'operating_differs' AND status = 'open'"
    )
    assert one(db, opened) == 1
    archived = one(db, "SELECT list(archive_path) || list(reading_path) FROM operating_files")
    assert len(archived) == 4
    assert all((root / path).is_file() for path in archived)

    fin_output("figures", "delete", "acme", "2")

    assert one(db, opened) == 0
    assert one(db, "SELECT list(file_name) FROM operating_files") == ["mis.pdf"]
    assert one(audit_db_path(root), "SELECT count(*) FROM deletions") == 1


def test_fin_delete_removes_the_deal_page_clears_profiles_and_withdraws_entries(
    root: Path, tmp_path: Path
) -> None:
    fin_output(
        "ingest", "acme", str(write_trial_balance(tmp_path / "a.xlsx")), "--kind", "trial_balance"
    )
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute("UPDATE column_profiles SET company = 'acme', file_name = 'a.xlsx'")
    view_dir(root, "acme").mkdir(parents=True)
    (view_dir(root, "acme") / "deal.json").write_text("{}", encoding="utf-8")
    view_dir(root, "beta").mkdir(parents=True)
    new = NewEntry("Use the lower figure", "use the lower figure", "sources", "acme")
    assert add_entry(root, new, via="cli", actor=USER).ok

    found = delete_company(Run("delete", {}, root), "acme", actor=USER)

    assert not view_dir(root, "acme").exists()
    assert view_dir(root, "beta").is_dir()
    assert found["column_profiles_cleared"] == 1
    assert one(dictionary_db_path(root), "SELECT count(company) FROM column_profiles") == 0
    (entry,) = load_playbook(root).entries
    assert entry.status == "withdrawn"
    assert found["playbook_withdrawn"] == [entry.id]


def test_every_shared_table_with_a_company_column_is_listed(root: Path) -> None:
    with connect(dictionary_db_path(root)) as con:
        tables = {
            t
            for (t,) in con.execute(
                "SELECT c.table_name FROM information_schema.columns c "
                "JOIN information_schema.tables t USING (table_name) "
                "WHERE c.column_name = 'company' AND t.table_type = 'BASE TABLE'"
            ).fetchall()
        }
    assert tables == set(SHARED["dictionary"])


def test_audit_rows_of_a_block_that_fails_never_reach_the_audit_log(root: Path) -> None:
    run = Run("test", {}, root)
    row = {"company": "acme", "files_removed": "[]", "row_counts": "{}", "backup_path": "b"}
    with pytest.raises(ValueError), run.holding():
        run.record("deletions", row)
        raise ValueError("the transaction rolled back")
    with run.holding():
        run.record("deletions", row | {"backup_path": "kept"})
    run.flush()
    assert one(audit_db_path(root), "SELECT list(backup_path) FROM deletions") == ["kept"]


def test_a_statements_pdf_check_writes_no_notes(data_root: Path, samples: Path) -> None:
    fin_output("init")
    pdf = samples / "clean/tarang/Tarang_Industrial_Services_Annual_Report_FY2024-25.pdf"
    fin_output("ingest", "tarang", str(pdf), "--check")
    assert not notes_dir(data_root, "tarang").exists()


def _inventories(root: Path, value: int) -> None:
    """A loaded statements document (doc_id 1) whose FY25 standalone inventories are `value`."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (1, 'fs.xlsx', 'fs', 1, 'FY25', "
            "'standalone', 'loaded', 'x', 'r0', ?)",
            [utcnow()],
        )
        con.execute(
            "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (1, 1, 'BS', 'C9', "
            "'balance_sheet', '', 'Inventories', '', '', 1, 'r0')"
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (1, 1, 'inventories', 'FY25', "
            "DATE '2025-03-31', 'standalone', ?, true, 'r0', 'FY25', 12)",
            [value],
        )


def _stock(path: Path, closing: int) -> Path:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for line in ("Acme Ltd", "Stock Summary (Rs. in Rupees)", "1-Apr-2024 to 31-Mar-2025"):
        sheet.append([line])
    sheet.append(["Item", "Stock Group", "Unit", "Godown", "Opening Quantity", "Opening Value",
                  "Inwards Quantity", "Inwards Value", "Outwards Quantity", "Outwards Value",
                  "Closing Quantity", "Closing Value"])  # fmt: skip
    sheet.append(["Steel", "Raw", "MT", None, 0, 0, 10, closing, 0, 0, 10, closing])
    book.save(path)
    return path


@pytest.mark.timeout(240)
def test_the_stock_register_is_compared_again_when_the_statements_change(
    root: Path, tmp_path: Path
) -> None:
    _inventories(root, 500000)
    fin_output("ingest", "acme", str(_stock(tmp_path / "stock.xlsx", 100000)), "--kind", "stock")
    differs = "SELECT count(*) FROM findings WHERE finding = 'stock_differs' AND status = 'open'"
    db = company_db_path(root, "acme")
    assert one(db, differs) == 1

    fin_output("document", "delete", "acme", "1")

    assert one(db, differs) == 0


def test_a_file_of_two_years_is_read_again_with_another_profile(root: Path, tmp_path: Path) -> None:
    path = _stock(tmp_path / "stock.xlsx", 100000)
    book = load_workbook(path)
    earlier = book.copy_worksheet(book.worksheets[0])
    earlier["A3"] = "1-Apr-2023 to 31-Mar-2024"
    book.save(path)
    fin_output("engagement", "open", "beta", "--periods", "FY24,FY25")
    fin_output("ingest", "beta", str(path), "--kind", "stock")
    db = company_db_path(root, "beta")
    with connect(db, write=True) as con:
        con.execute("UPDATE source_files SET profile_sha256 = 'another'")

    fin_output("ingest", "beta", str(path), "--kind", "stock", "--profile", "stock_summary")

    in_use = "SELECT list(period ORDER BY period) FROM source_files WHERE status = 'loaded'"
    assert one(db, in_use) == ["FY24", "FY25"]
    assert one(db, "SELECT count(*) FROM source_files WHERE status = 'superseded'") == 2

"""`fin ingest <co> <folder>`: every file recognised by its content, what is new loaded once, and a
short summary of the rest (docs/product.md, "Loading a folder")."""

import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook

from fin.db import schema
from fin.db.conn import connect
from fin.extract.profiles import load_profile
from fin.extract.quick import HEAD_ROWS, head_of
from fin.extract.registers import best_fit
from fin.intake import store, walk
from fin.intake.kinds import REASONS
from fin.paths import audit_db_path, company_db_path, dataroom_dir
from tests.helpers import execute, fin, fin_output, rows
from tests.register_fixtures import (
    PURCHASE_HEADERS,
    SALES_HEADERS,
    purchase_line,
    sales_line,
    write_registers,
)
from tests.synthetic_pdf import BALANCE_SHEET, PROFIT_AND_LOSS, WIDTH, write_pdf
from tests.tally_fixtures import (
    VOUCHERS,
    write_ledger_vouchers,
    write_trial_balance,
    write_unknown_layout,
)
from tests.unit.test_column_profiles import draft, write_renamed

LEDGER_PDF = [
    (50, 50, "Ledger: Rent"),
    (50, 65, "1-Apr-2023 to 31-Mar-2024"),
    (50, 85, "Date"),
    (120, 85, "Particulars"),
    (400, 85, "Debit"),
    (50, 105, "01-05-2023"),
    (120, 105, "Axis Bank"),
    (400, 105, "10,000.00"),
]


def write_databook(path: Path) -> Path:
    """A synthetic adviser's databook: a quality of earnings sheet beside an income statement."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Income statement"
    for line in (["INR million", "FY24", "FY25"], ["Revenue", 100, 120]):
        sheet.append(line)
    book.create_sheet("2. Quality of Earnings").append(["Reported EBITDA", 20, 25])
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path


@pytest.fixture
def room(init_root: Path, tmp_path: Path) -> Path:
    """Nested folders, an archive, a copy of a file inside it, a ledger PDF, an unknown workbook,
    an adviser's databook, a Google Sheets link and a hidden file."""
    room = tmp_path / "My Drive" / "Acme deal"
    for sub in ("books/fy25", "misc", "statements"):
        (room / sub).mkdir(parents=True)
    write_ledger_vouchers(room / "books" / "a_ledger_vouchers.xlsx", list(VOUCHERS))
    tb = write_trial_balance(room / "books" / "fy25" / "trial_balance.xlsx")
    write_pdf(room / "books" / "fy25" / "ledger_fy24.pdf", LEDGER_PDF)
    write_unknown_layout(room / "misc" / "notes.xlsx")
    (room / "misc" / "payroll.gsheet").write_text('{"url": "https://docs.google.com/x"}')
    write_pdf(room / "statements" / "annual.pdf", BALANCE_SHEET, PROFIT_AND_LOSS, width=WIDTH)
    write_databook(room / "reference" / "fdd_databook.xlsx")
    (room / ".DS_Store").write_bytes(b"hidden")
    registers = write_registers(tmp_path / "billing.xlsx")
    with zipfile.ZipFile(room / "registers.zip", "w") as archive:
        archive.write(registers, "billing/registers.xlsx")
        archive.write(tb, "tb_copy.xlsx")
    return room


def files(*args: str, code: int = 0) -> dict[str, dict[str, Any]]:
    """Each file of the one folder `fin ingest acme <args>` reports, by name."""
    [folder] = json.loads(fin_output("ingest", "acme", *args, "--json", code=code))["folders"]
    return {f["file"]: f for f in folder["files"]}


def counts(root: Path) -> tuple[Any, ...]:
    [found] = rows(
        root,
        "SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM source_files), "
        "(SELECT count(*) FROM reference_files)",
    )
    return found


def test_a_check_names_every_file_and_writes_nothing(init_root: Path, room: Path) -> None:
    found = files(str(room), "--check")

    assert {name: (f["state"], f.get("kind"), f.get("reason")) for name, f in found.items()} == {
        "books/a_ledger_vouchers.xlsx": ("waiting for an engagement", "ledger_vouchers", None),
        "books/fy25/ledger_fy24.pdf": ("not loaded", "unknown", "pdf_no_statement"),
        "books/fy25/trial_balance.xlsx": ("waiting for an engagement", "trial_balance", None),
        "misc/notes.xlsx": ("as plain tables", "unknown", "no_layout"),
        "misc/payroll.gsheet": ("not loaded", "unknown", "google_link"),
        "reference/fdd_databook.xlsx": ("to load", "reference_databook", None),
        "registers.zip": ("archive", None, None),
        "registers.zip/billing/registers.xlsx": ("waiting for an engagement", "registers", None),
        "registers.zip/tb_copy.xlsx": ("copy", None, None),
        "statements/annual.pdf": ("to load", "statements", None),
    }
    assert found["books/fy25/trial_balance.xlsx"]["period"] == "2024-04-01 to 2025-03-31"
    assert not company_db_path(init_root, "acme").exists()


def test_a_folder_loads_what_is_new_once_and_says_what_is_left(init_root: Path, room: Path) -> None:
    first = fin_output("ingest", "acme", str(room))

    assert "2 loaded, 1 as plain tables, 3 waiting for an engagement, 2 not loaded, 1 copy" in first
    assert "stored as 1 plain tables for `fin sql`: 1 files no kind reads" in first
    assert "need an open engagement: ledger_vouchers 1, trial_balance 1, registers 1" in first
    assert "kept apart from the company's figures: reference/fdd_databook.xlsx" in first
    assert "not loaded: misc/payroll.gsheet: a link, not a file\n" in first
    assert "choose File > Download > Microsoft Excel" in first
    assert counts(init_root) == (1, 0, 1)

    fin_output("engagement", "open", "acme", "--periods", "FY25")
    second = fin_output("ingest", "acme")

    assert "3 loaded, 2 already loaded, 1 as plain tables, 2 not loaded, 1 copy" in second
    assert "not loaded, as before: books/fy25/ledger_fy24.pdf, misc/payroll.gsheet" in second
    assert counts(init_root) == (1, 3, 1)
    assert "9 files" in second and "5 already loaded" in fin_output("ingest", "acme")
    assert counts(init_root) == (1, 3, 1)


def test_the_trial_balance_loads_before_the_vouchers_under_one_run(
    init_root: Path, room: Path
) -> None:
    fin_output("ingest", "acme", str(room))
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    fin_output("ingest", "acme")

    loaded = rows(init_root, "SELECT kind, run_id FROM source_files ORDER BY file_id")
    assert [kind for kind, _ in loaded] == ["trial_balance", "ledger_vouchers", "registers"]
    with connect(audit_db_path(init_root)) as con:
        runs = con.execute("SELECT DISTINCT run_id FROM runs WHERE command = 'ingest'").fetchall()
    assert {run for _, run in loaded} < {run for (run,) in runs}
    assert len({run for _, run in loaded}) == 1


def test_an_unchanged_file_is_not_read_again_and_a_changed_one_is(
    init_root: Path, room: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fin_output("ingest", "acme", str(room))
    read: list[str] = []
    real = walk.content_hash
    monkeypatch.setattr(walk, "content_hash", lambda p: read.append(p.name) or real(p))
    fin_output("ingest", "acme")
    assert read == []

    book = load_workbook(room / "misc" / "notes.xlsx")
    book.worksheets[0]["A9"] = "one more line"
    book.save(room / "misc" / "notes.xlsx")
    assert (
        "misc/notes.xlsx"
        in json.loads(fin_output("status", "acme", "--json"))[0]["files_not_loaded"]
    )
    fin_output("ingest", "acme")
    assert read == ["notes.xlsx"]


def test_a_changed_statement_says_its_earlier_version_is_loaded(
    init_root: Path, room: Path
) -> None:
    annual = room / "statements" / "annual.pdf"
    fin_output("ingest", "acme", str(room))
    write_pdf(annual, BALANCE_SHEET, [*PROFIT_AND_LOSS, (50, 700, "Reissued")], width=WIDTH)

    shown = fin_output("ingest", "acme")

    assert "statements/annual.pdf: its earlier version is doc_id 1" in shown
    assert "fin document delete acme <doc_id>" in shown


def test_a_deleted_file_is_not_loaded_again_by_its_folder_but_by_its_name(
    init_root: Path, room: Path
) -> None:
    fin_output("ingest", "acme", str(room))
    fin_output("document", "delete", "acme", "1")

    assert "deleted from fin before, not loaded again: statements/annual.pdf" in fin_output(
        "ingest", "acme"
    )
    assert counts(init_root)[0] == 0
    fin_output("ingest", "acme", str(room / "statements" / "annual.pdf"))
    assert counts(init_root)[0] == 1


def test_a_file_deleted_before_any_folder_held_it_stays_deleted(
    init_root: Path, room: Path
) -> None:
    annual = str(room / "statements" / "annual.pdf")
    fin_output("ingest", "acme", annual, "--kind", "statements")
    fin_output("document", "delete", "acme", "1")

    assert files(str(room))["statements/annual.pdf"]["state"] == "removed by you"
    assert counts(init_root)[0] == 0
    fin_output("ingest", "acme", annual)
    assert counts(init_root)[0] == 1


def test_a_folder_that_is_gone_is_named_and_the_others_load(
    init_root: Path, room: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    fin_output("ingest", "acme", str(room / "statements"))
    fin_output("ingest", "acme", str(other))
    other.rmdir()
    write_pdf(room / "statements" / "more.pdf", BALANCE_SHEET, width=WIDTH)

    shown = fin_output("ingest", "acme")

    assert "2 files in" in shown and "1 loaded, 1 already loaded" in shown
    assert f"not looked at, the folder is not there now: {other}" in shown
    shutil.rmtree(room / "statements")
    assert "does not exist; give the company's folder" in fin_output("ingest", "acme", code=1)


def test_a_check_of_one_databook_says_it_is_kept_apart(init_root: Path, room: Path) -> None:
    shown = fin_output("ingest", "acme", str(room / "reference" / "fdd_databook.xlsx"), "--check")

    assert "kept apart from the company's figures: fdd_databook.xlsx" in shown
    assert not company_db_path(init_root, "acme").exists()


def test_a_check_hides_an_account_number_in_a_file_name(init_root: Path, tmp_path: Path) -> None:
    folder = tmp_path / "bank"
    folder.mkdir()
    write_unknown_layout(folder / "statement 123456789012.xlsx")

    assert "123456789012" not in fin_output("ingest", "acme", str(folder), "--check", "--json")


def test_one_file_is_recognised_as_a_folders_file_is(init_root: Path, room: Path) -> None:
    fin_output("ingest", "acme", str(room / "statements" / "annual.pdf"))
    fin_output("engagement", "open", "acme", "--periods", "FY25")

    shown = fin_output("ingest", "acme", str(room / "books" / "fy25" / "trial_balance.xlsx"))
    book = fin_output("ingest", "acme", str(room / "reference" / "fdd_databook.xlsx"))

    assert "loaded as source file_id 1 (trial_balance FY25" in shown
    assert "reference file #1" in book
    assert counts(init_root) == (1, 1, 1)


def test_the_companys_own_workbook_taken_for_a_databook_loads_when_the_user_says_so(
    init_root: Path, room: Path
) -> None:
    path = str(room / "reference" / "fdd_databook.xlsx")
    assert "as doc_id 1 version 1" in fin_output("ingest", "acme", path, "--kind", "statements")
    assert counts(init_root) == (1, 0, 0)


def test_one_link_file_says_what_to_do(init_root: Path, room: Path) -> None:
    shown = fin_output("ingest", "acme", str(room / "misc" / "payroll.gsheet"), code=1)
    assert "failed (E103: a link, not a file)" in shown
    assert "File > Download > Microsoft Excel" in shown
    assert not company_db_path(init_root, "acme").exists()


def test_a_file_that_is_online_only_is_listed_and_never_opened(
    init_root: Path, room: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Dataless:
        st_flags = store.DATALESS

        def __init__(self, found: os.stat_result) -> None:
            self.st_size, self.st_mtime_ns = found.st_size, found.st_mtime_ns

    monkeypatch.setattr(
        store, "_stat", lambda p: Dataless(p.stat()) if p.name == "annual.pdf" else p.stat()
    )
    monkeypatch.setattr(walk, "content_hash", _never("annual.pdf", walk.content_hash))

    shown = fin_output("ingest", "acme", str(room))

    assert "statements/annual.pdf: online only" in shown
    assert "choose Available offline" in shown


def _never(name: str, real: Any) -> Any:
    def read(path: Path) -> str:
        assert path.name != name
        return real(path)

    return read


def test_a_statements_file_with_no_unit_line_is_held_with_a_finding(
    init_root: Path, tmp_path: Path
) -> None:
    room = tmp_path / "unitless"
    room.mkdir()
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Balance Sheet"
    for line in (["Balance Sheet"], ["Particulars", "Note", "31.03.2025", "31.03.2024"]):
        sheet.append(line)
    sheet.append(["Borrowings", "5", 1200.5, 1000])
    book.save(room / "bs.xlsx")

    assert "bs.xlsx: doc_id 1, 1 findings" in fin_output("ingest", "acme", str(room))

    assert rows(init_root, "SELECT finding FROM findings WHERE check_name = 'not_read'") == [
        ("unit_not_stated",)
    ]
    for again in (("acme",), ("acme", str(room), "--check")):
        shown = fin_output("ingest", *again)
        assert "1 files" in shown and "1 held" in shown
        assert "bs.xlsx: doc_id 1\n  next: fin findings list acme" in shown
    assert files(str(room), "--check")["bs.xlsx"]["state"] == "held"


def test_a_failed_file_does_not_stop_the_others_and_is_tried_again(
    init_root: Path, room: Path
) -> None:
    fin_output("ingest", "acme", str(room))
    fin_output("engagement", "open", "acme", "--periods", "FY23")

    shown = fin_output("ingest", "acme", code=1)

    assert "failed: books/fy25/trial_balance.xlsx: failed (E808" in shown
    assert "failed: books/a_ledger_vouchers.xlsx: failed (E808" in shown
    assert "failed: books/fy25/trial_balance.xlsx" in fin_output("ingest", "acme", code=1)


def test_every_file_not_loaded_has_a_reason_and_a_next_step(init_root: Path, room: Path) -> None:
    (room / "misc" / "contract.docx").write_bytes(b"not a zip")
    (room / "misc" / "scan.png").write_bytes(b"a picture")
    (room / "misc" / "broken.xlsx").write_bytes(b"not a zip")
    (room / "misc" / "more.rar").write_bytes(b"rar")
    (room / "misc" / "nothing.xlsx").write_bytes(b"")
    (room / "misc" / "tb_link.xlsx").symlink_to(room / "books" / "fy25" / "trial_balance.xlsx")

    found = {name: f["reason"] for name, f in files(str(room), "--check").items() if "reason" in f}
    shown = fin_output("ingest", "acme", str(room))

    assert found == {
        "books/fy25/ledger_fy24.pdf": "pdf_no_statement",
        "misc/broken.xlsx": "unreadable",
        "misc/contract.docx": "unreadable",
        "misc/more.rar": "archive_type",
        "misc/notes.xlsx": "no_layout",
        "misc/nothing.xlsx": "empty",
        "misc/payroll.gsheet": "google_link",
        "misc/scan.png": "file_type",
        "misc/tb_link.xlsx": "link",
    }
    assert "misc/notes.xlsx" not in shown
    for reason in set(found.values()) - {"no_layout"}:
        why, step = REASONS[reason]
        assert f": {why}\n  next: {step.replace('<company>', 'acme')}\n" in shown


def test_a_missing_folder_and_one_that_holds_the_data_folder(
    init_root: Path, tmp_path: Path
) -> None:
    assert "E101" in fin_output("ingest", "acme", str(tmp_path / "none"), code=1)
    assert "E814" in fin_output("ingest", "acme", str(init_root.parent), code=2)


def test_a_folder_without_files_says_so(init_root: Path, tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    assert "0 files in" in fin("ingest", "acme", str(tmp_path / "empty")).stdout


def _archive_with(room: Path, *entries: tuple[zipfile.ZipInfo | str, bytes]) -> Path:
    room.mkdir()
    with zipfile.ZipFile(room / "data.zip", "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return room


def _refused(root: Path, room: Path) -> str | None:
    [(name, found)] = files(str(room), "--check").items()
    assert (name, found["kind"]) == ("data.zip", "archive")
    assert not dataroom_dir(root, "acme").exists() or not any(dataroom_dir(root, "acme").iterdir())
    return found["reason"]


@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "/evil.txt", "C:/evil.txt"])
def test_an_entry_outside_the_archive_folder_is_refused(
    init_root: Path, tmp_path: Path, name: str
) -> None:
    room = _archive_with(tmp_path / "room", ("ok.txt", b"fine"), (name, b"bad"))
    assert _refused(init_root, room) == "archive_unsafe"
    assert not (tmp_path / "evil.txt").exists()
    assert not (init_root / "dataroom" / "evil.txt").exists()
    assert not (init_root / "evil.txt").exists()


def test_a_link_entry_is_refused(init_root: Path, tmp_path: Path) -> None:
    link = zipfile.ZipInfo("link.txt")
    link.external_attr = 0o120777 << 16
    room = _archive_with(tmp_path / "room", (link, b"/etc/passwd"))
    assert _refused(init_root, room) == "archive_unsafe"


def _limit(root: Path, megabytes: int) -> None:
    config = root / "config.toml"
    lines = [
        f"archive_limit_mb = {megabytes}" if line.startswith("archive_limit_mb") else line
        for line in config.read_text(encoding="utf-8").splitlines()
    ]
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_an_archive_over_the_limit_unpacks_once_the_limit_is_raised(
    init_root: Path, tmp_path: Path
) -> None:
    _limit(init_root, 1)
    room = _archive_with(tmp_path / "room", ("big.bin", b"0" * (1024 * 1024 + 1)))
    assert _refused(init_root, room) == "archive_too_large"
    _limit(init_root, 2048)
    assert files(str(room), "--check")["data.zip/big.bin"]["reason"] == "file_type"


def test_an_archive_of_archives_shares_one_budget(init_root: Path, tmp_path: Path) -> None:
    _limit(init_root, 1)
    inner: list[tuple[str, bytes]] = []
    for name, data in (("a", b"0"), ("b", b"1")):
        path = tmp_path / f"{name}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("part.bin", data * (700 * 1024))
        inner.append((path.name, path.read_bytes()))
    room = _archive_with(tmp_path / "room", *inner)
    assert {name: f.get("reason") for name, f in files(str(room), "--check").items()} == {
        "data.zip": None,
        "data.zip/a.zip": None,
        "data.zip/a.zip/part.bin": "file_type",
        "data.zip/b.zip": "archive_too_large",
    }


@pytest.mark.parametrize(
    "entries",
    [[("a", b"file"), ("a/b.txt", b"under a file")], [("a/b.txt", b"x"), ("a", b"file over")]],
)
def test_a_file_entry_and_a_folder_entry_with_one_path_are_refused(
    init_root: Path, tmp_path: Path, entries: list[tuple[str, bytes]]
) -> None:
    assert _refused(init_root, _archive_with(tmp_path / "room", *entries)) == "archive_unsafe"


def test_a_damaged_archive_is_refused(init_root: Path, tmp_path: Path) -> None:
    room = tmp_path / "room"
    room.mkdir()
    (room / "data.zip").write_bytes(b"PK not really")
    assert _refused(init_root, room) == "archive_unreadable"


def test_register_parts_on_one_sheet_do_not_fit() -> None:
    profile = load_profile("billing_registers")
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for row in (SALES_HEADERS, sales_line(1, "Asha", 100.0), [], PURCHASE_HEADERS):
        sheet.append(row)
    sheet.append(purchase_line(1, "Kiran", 50.0))
    problems: list[str] = []
    assert best_fit(book, [profile], problems) is None
    assert problems == [
        "billing_registers: sheet Sheet has both the sales and purchase headers; give the profile "
        "only the one it is"
    ]
    apart = Workbook()
    first = apart.active
    assert first is not None
    first.append(SALES_HEADERS)
    first.append(sales_line(1, "Asha", 100.0))
    second = apart.create_sheet("Purchases")
    second.append(PURCHASE_HEADERS)
    second.append(purchase_line(1, "Kiran", 50.0))
    hit = best_fit(apart, [profile])
    assert hit is not None
    assert hit[0] == profile
    assert {part: [sheet.title for sheet, _ in hits] for part, hits in hit[1].items()} == {
        "sales": ["Sheet"],
        "purchase": ["Purchases"],
    }


def test_a_copy_of_the_folder_elsewhere_loads_nothing_twice(
    init_root: Path, room: Path, tmp_path: Path
) -> None:
    fin_output("ingest", "acme", str(room))
    before = counts(init_root)
    moved = tmp_path / "moved"
    shutil.move(room, moved)
    fin_output("ingest", "acme", str(moved))
    assert counts(init_root) == before


@pytest.mark.parametrize("args", [(), ("--check",)])
def test_a_deal_of_an_earlier_fin_gets_the_intake_tables_first(
    init_root: Path, args: tuple[str, ...]
) -> None:
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    execute(init_root, "DROP TABLE intake_files")
    execute(init_root, "DROP TABLE intake_folders")
    execute(init_root, f"DROP MACRO {schema.STAMP}")
    schema._checked.clear()
    inbox = init_root / "inbox" / "acme"
    inbox.mkdir(parents=True, exist_ok=True)
    write_trial_balance(inbox / "tb.xlsx")

    state = "to load" if args else "loaded"
    assert files(*args)["tb.xlsx"]["state"] == state


def test_a_deleted_content_stays_deleted_when_its_path_took_another_file(
    init_root: Path, tmp_path: Path
) -> None:
    room = tmp_path / "deal"
    room.mkdir()
    write_pdf(room / "annual.pdf", BALANCE_SHEET, PROFIT_AND_LOSS, width=WIDTH)
    first = (room / "annual.pdf").read_bytes()
    fin_output("ingest", "acme", str(room))
    fin_output("document", "delete", "acme", "1")
    write_pdf(room / "annual.pdf", BALANCE_SHEET, width=WIDTH)
    fin_output("ingest", "acme")
    (room / "again.pdf").write_bytes(first)

    found = files()

    assert {name: f["state"] for name, f in found.items()} == {
        "again.pdf": "removed by you",
        "annual.pdf": "already loaded",
    }
    assert counts(init_root)[0] == 1


def test_a_first_folder_with_nothing_to_load_is_remembered(init_root: Path, tmp_path: Path) -> None:
    room = tmp_path / "links"
    room.mkdir()
    (room / "tb.gsheet").write_text("{}")
    fin_output("ingest", "acme", str(room))
    write_pdf(room / "annual.pdf", BALANCE_SHEET, PROFIT_AND_LOSS, width=WIDTH)

    assert files()["annual.pdf"]["state"] == "loaded"


def test_an_empty_inbox_leaves_no_company_behind(init_root: Path) -> None:
    (init_root / "inbox" / "acme").mkdir(parents=True, exist_ok=True)
    fin_output("ingest", "acme")
    assert not company_db_path(init_root, "acme").exists()


def test_a_file_not_loaded_is_named_again_when_its_profile_was_withdrawn(
    init_root: Path, tmp_path: Path
) -> None:
    room = tmp_path / "hr"
    room.mkdir()
    export = str(write_renamed(room / "staff.xlsx"))

    def confirm(name: str) -> None:
        text = str(draft(tmp_path, name=name))
        fin_output("engagement", "open", "acme", "--periods", "FY25")
        fin_output("profile", "propose", "acme", export, "--kind", "payroll", "--from", text)
        fin_output("profile", "confirm", name)

    confirm("hr_export")
    fin_output("engagement", "close", "acme")
    found = files(str(room))["staff.xlsx"]
    assert (found["state"], found["profile"]) == ("waiting for an engagement", "hr_export")
    fin_output("profile", "withdraw", "hr_export")
    confirm("hr_export_2")

    found = files()["staff.xlsx"]
    assert (found["state"], found["profile"]) == ("loaded", "hr_export_2")


def test_status_counts_a_changed_file_once_and_not_its_old_content(
    init_root: Path, tmp_path: Path
) -> None:
    room = tmp_path / "books"
    room.mkdir()
    tb = write_trial_balance(room / "tb.xlsx")
    fin_output("ingest", "acme", str(room))
    book = load_workbook(tb)
    book.worksheets[0]["Z99"] = "edited"
    book.save(tb)

    def waiting() -> list[str]:
        return json.loads(fin_output("status", "acme", "--json"))[0]["files_not_loaded"]

    assert waiting() == ["tb.xlsx"]
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    fin_output("ingest", "acme", str(tb), "--kind", "trial_balance")
    assert waiting() == []


def _tables(root: Path) -> list[tuple[Any, ...]]:
    return rows(
        root,
        "SELECT file_name, sheet FROM table_files JOIN table_sheets USING (file_id) ORDER BY ALL",
    )


def test_what_no_kind_reads_is_a_plain_table_until_it_loads_as_its_kind(
    init_root: Path, room: Path
) -> None:
    book = load_workbook(room / "books" / "fy25" / "trial_balance.xlsx")
    book.create_sheet("Remarks").append(["Checked by", "Asha"])
    book.save(path := room / "books" / "fy25" / "tb_remarks.xlsx")
    fin_output("ingest", "acme", str(path), "--kind", "table")
    assert len(_tables(init_root)) == 2

    fin_output("ingest", "acme", str(room))
    assert ("notes.xlsx",) in {(name,) for name, _ in _tables(init_root)}
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    (room / "books" / "fy25" / "trial_balance.xlsx").unlink()
    fin_output("ingest", "acme")

    assert ("trial_balance",) in rows(init_root, "SELECT kind FROM source_files")
    assert [s for name, s in _tables(init_root) if name == "tb_remarks.xlsx"] == ["Remarks"]


def test_a_table_the_user_deleted_is_not_stored_again_by_the_folder(
    init_root: Path, room: Path
) -> None:
    fin_output("ingest", "acme", str(room))
    [(file_id,)] = rows(init_root, "SELECT file_id FROM table_files")
    fin_output("document", "delete-table", "acme", str(file_id))

    assert "not loaded again: misc/notes.xlsx" in fin_output("ingest", "acme")
    assert _tables(init_root) == []


def test_files_of_a_likely_kind_wait_for_a_profile_with_one_next_step(
    init_root: Path, tmp_path: Path
) -> None:
    for name in ("Sales Register Apr.xlsx", "Sales Register May.xlsx"):
        (tmp_path / "room").mkdir(exist_ok=True)
        book = Workbook()
        assert book.active is not None
        for line in (["Ref", "Who", "Worth"], [name, "Asha", 5]):
            book.active.append(line)
        book.save(tmp_path / "room" / name)

    shown = fin_output("ingest", "acme", str(tmp_path / "room"))

    assert "2: Sales Register Apr.xlsx, Sales Register May.xlsx" in shown
    assert shown.count("fin profile propose acme") == 1


def test_status_names_a_file_fin_cannot_load(init_root: Path, room: Path) -> None:
    (room / "misc" / "broken.xlsx").write_bytes(b"not a zip")
    fin_output("ingest", "acme", str(room))

    [found] = json.loads(fin_output("status", "acme", "--json"))
    assert "misc/broken.xlsx" in found["files_unread"]
    shown = fin_output("status", "acme")
    assert "files fin cannot load: " in shown and "misc/broken.xlsx" in shown


def test_a_folder_counts_its_plain_tables_and_remembers_why_one_failed(
    init_root: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "words"
    folder.mkdir()
    (folder / "people.csv").write_text("who,what\nAsha,lead\n")
    with zipfile.ZipFile(folder / "terms.docx", "w") as archive:
        archive.writestr("word/document.xml", "not xml")

    said = fin("ingest", "acme", str(folder)).output
    assert "loaded 1, skipped 0, failed 1" in said

    [found] = json.loads(fin_output("status", "acme", "--json"))
    assert found["files_unread"] == {
        "terms.docx": "failed (E101: terms.docx: not a readable Word or PowerPoint file)"
    }


def test_a_check_of_a_file_no_kind_reads_shows_its_tables(init_root: Path, tmp_path: Path) -> None:
    path = tmp_path / "people.csv"
    path.write_text("who,what\nAsha,lead\n")

    shown = fin_output("ingest", "acme", str(path), "--check")

    assert "people.csv read as plain tables:" in shown and "who VARCHAR" in shown


def test_a_large_workbook_is_recognised_by_its_head_with_all_its_sheets(tmp_path: Path) -> None:
    book = Workbook()
    assert book.active is not None
    for n in range(HEAD_ROWS * 40):
        book.active.append([n, f"line {n * 7919}", n * 3])
    book.create_sheet("Second").append(["last sheet"])
    book.save(path := tmp_path / "large.xlsx")
    (tmp_path / "head").mkdir()

    head = load_workbook(head_of(path, tmp_path / "head"))

    assert head.sheetnames == ["Sheet", "Second"]
    assert head["Sheet"].max_row == HEAD_ROWS
    assert head["Sheet"].cell(HEAD_ROWS, 1).value == HEAD_ROWS - 1
    assert head["Second"]["A1"].value == "last sheet"


def test_a_file_loaded_as_its_kind_is_not_stored_as_tables_once_its_profile_is_withdrawn(
    init_root: Path, tmp_path: Path
) -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for line in (
        ["Trial Balance, 1-Apr-2023 to 31-Mar-2024"],
        ["Main Group", "GL Name", "Closing Dr", "Closing Cr"],
        ["Sales Accounts", "Castings", 0, 900],
        ["Current Assets", "Orchid Ltd", 900, 0],
    ):
        sheet.append(line)
    path = tmp_path / "gl.xlsx"
    book.save(path)
    fin_output("engagement", "open", "acme", "--periods", "FY24")
    fin_output("profile", "propose", "acme", str(path), "--name", "gl")
    fin_output("profile", "confirm", "gl")
    fin_output("ingest", "acme", str(path), "--kind", "trial_balance")
    fin_output("profile", "withdraw", "gl")

    assert "already loaded" in fin("ingest", "acme", str(path)).output
    assert rows(init_root, "SELECT count(*) FROM table_files") == [(0,)]


def test_a_workbook_with_no_cell_is_a_failure_that_says_so(init_root: Path, tmp_path: Path) -> None:
    room = tmp_path / "deal"
    room.mkdir()
    Workbook().save(room / "blank.xlsx")

    out = fin("ingest", "acme", str(room))

    assert out.exit_code == 1
    assert "E204" in out.output

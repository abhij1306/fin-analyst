"""fin dataroom scan|plan (SPEC-13 PR 1): a synthetic data room scans to the checked-in plan."""

import json
import shutil
import zipfile
from pathlib import Path

import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.cli import app
from fin.dataroom.kinds import REASONS
from fin.dataroom.scan import read_plan
from fin.extract.profiles import load_profile
from fin.extract.registers import best_fit
from fin.paths import dataroom_dir
from tests.register_fixtures import (
    PURCHASE_HEADERS,
    SALES_HEADERS,
    purchase_line,
    sales_line,
    write_registers,
)
from tests.synthetic_pdf import BALANCE_SHEET, PROFIT_AND_LOSS, WIDTH, write_pdf
from tests.tally_fixtures import write_trial_balance, write_unknown_layout

EXPECTED = Path(__file__).parents[1] / "fixtures" / "dataroom" / "expected_plan.json"
SHOWN = ("path", "kind", "profile", "period", "reason", "next_step", "duplicates")
runner = CliRunner()

LEDGER_PDF = [
    (50, 50, "Ledger: Rent"),
    (50, 65, "1-Apr-2023 to 31-Mar-2024"),
    (50, 85, "Date"),
    (120, 85, "Particulars"),
    (400, 85, "Debit"),
    (480, 85, "Credit"),
    (50, 105, "01-05-2023"),
    (120, 105, "Axis Bank"),
    (400, 105, "10,000.00"),
]


def write_databook(path: Path) -> Path:
    """A synthetic adviser's databook: a quality of earnings sheet beside an income statement."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Income statement"
    sheet.append(["INR million", "FY24", "FY25"])
    sheet.append(["Revenue", 100, 120])
    qoe = book.create_sheet("2. Quality of Earnings")
    qoe.append(["Reported EBITDA", 20, 25])
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path


def make_room(tmp_path: Path) -> Path:
    """Nested folders, one archive, two duplicate files (one inside the archive), one PDF ledger,
    one unknown file, an adviser's databook and a hidden file."""
    room = tmp_path / "room"
    (room / "books" / "fy25").mkdir(parents=True)
    (room / "misc").mkdir()
    (room / "statements").mkdir()
    tb = write_trial_balance(room / "books" / "fy25" / "trial_balance.xlsx")
    write_pdf(room / "books" / "fy25" / "ledger_fy24.pdf", LEDGER_PDF)
    write_unknown_layout(room / "misc" / "notes.xlsx")
    write_pdf(room / "statements" / "annual.pdf", BALANCE_SHEET, PROFIT_AND_LOSS, width=WIDTH)
    write_databook(room / "reference" / "fdd_databook.xlsx")
    (room / ".DS_Store").write_bytes(b"hidden")
    registers = write_registers(tmp_path / "billing.xlsx")
    with zipfile.ZipFile(room / "registers.zip", "w") as archive:
        archive.write(registers, "billing/registers.xlsx")
        archive.write(tb, "tb_copy.xlsx")
    return room


def scan(*args: str) -> str:
    result = runner.invoke(app, ["dataroom", "scan", "acme", *args])
    assert result.exit_code == 0, result.output
    return result.output


def shown(root: Path) -> list[dict[str, object]]:
    return [{k: getattr(r, k) for k in SHOWN} for r in read_plan(root, "acme")]


def test_a_data_room_scans_to_the_expected_plan(init_root: Path, tmp_path: Path) -> None:
    room = make_room(tmp_path)
    scan(str(room))
    assert shown(init_root) == json.loads(EXPECTED.read_text(encoding="utf-8"))
    archive_dirs = list(dataroom_dir(init_root, "acme").iterdir())
    assert len(archive_dirs) == 1
    assert (archive_dirs[0] / "billing" / "registers.xlsx").is_file()


def test_the_plan_text_lists_files_duplicates_and_what_is_skipped(
    init_root: Path, tmp_path: Path
) -> None:
    output = scan(str(make_room(tmp_path)))
    assert "data-room plan for acme: 4 to load (0 approved), 2 skipped" in output
    assert "reference/fdd_databook.xlsx: reference_databook; not approved" in output
    assert "      duplicate: registers.zip/tb_copy.xlsx" in output
    assert "registers.zip: archive, unpacked" in output


def test_a_second_scan_adds_only_new_files(init_root: Path, tmp_path: Path) -> None:
    room = make_room(tmp_path)
    scan(str(room))
    before = read_plan(init_root, "acme")
    assert "scanned" in scan(str(room))
    assert read_plan(init_root, "acme") == before
    shutil.copy(room / "misc" / "notes.xlsx", room / "misc" / "notes_again.xlsx")
    write_unknown_layout(room / "misc" / "other.xlsx", title="Other balances")
    output = scan(str(room))
    assert "2 new in the plan" not in output
    assert "1 new in the plan, 1 new duplicate paths" in output
    after = read_plan(init_root, "acme")
    assert [r.path for r in after[len(before) :]] == ["misc/other.xlsx"]
    notes = next(r for r in after if r.path == "misc/notes.xlsx")
    assert notes.duplicates == ["misc/notes_again.xlsx"]


def test_a_reference_databook_cannot_be_proposed_as_company_data(
    init_root: Path, tmp_path: Path
) -> None:
    scan(str(make_room(tmp_path)))
    (row,) = [r for r in read_plan(init_root, "acme") if r.kind == "reference_databook"]
    args = ["dataroom", "propose", "acme", str(row.file_id), "--kind", "statements"]
    result = runner.invoke(app, [*args, "--reason", "accounts"])
    assert result.exit_code == 2
    assert "E819" in result.output
    assert "never as company data" in result.output
    assert read_plan(init_root, "acme")[row.file_id - 1].proposed_kind is None


def test_a_link_is_listed_and_cannot_be_proposed(init_root: Path, tmp_path: Path) -> None:
    room = tmp_path / "room"
    room.mkdir()
    outside = write_trial_balance(tmp_path / "outside.xlsx")
    try:
        (room / "tb.xlsx").symlink_to(outside)
    except OSError:
        pytest.skip("this system does not let the test make a link (CI on Linux does)")
    scan(str(room))
    (row,) = read_plan(init_root, "acme")
    assert (row.path, row.kind, row.sha256) == ("tb.xlsx", "unknown", None)
    assert (row.reason, row.next_step) == REASONS["link"]
    args = ["dataroom", "propose", "acme", str(row.file_id), "--kind", "trial_balance"]
    result = runner.invoke(app, [*args, "--reason", "balances"])
    assert result.exit_code == 2
    assert "E819" in result.output
    assert "a link is never followed" in result.output


def test_register_parts_on_one_sheet_do_not_fit(tmp_path: Path) -> None:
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


def test_every_unusable_file_in_the_plan_has_a_reason_and_a_next_step(
    init_root: Path, tmp_path: Path
) -> None:
    room = make_room(tmp_path)
    (room / "misc" / "contract.docx").write_bytes(b"not a workbook")
    (room / "misc" / "old.xls").write_bytes(b"old")
    (room / "misc" / "broken.xlsx").write_bytes(b"not a zip")
    (room / "misc" / "more.rar").write_bytes(b"rar")
    scan(str(room))
    skipped = {r.path: (r.reason, r.next_step) for r in read_plan(init_root, "acme") if r.reason}
    assert skipped == {
        "books/fy25/ledger_fy24.pdf": REASONS["pdf_no_statement"],
        "misc/broken.xlsx": REASONS["unreadable"],
        "misc/contract.docx": REASONS["file_type"],
        "misc/more.rar": REASONS["archive_type"],
        "misc/notes.xlsx": REASONS["no_layout"],
        "misc/old.xls": REASONS["unreadable"],
    }
    pdf_step = skipped["books/fy25/ledger_fy24.pdf"][1]
    assert "fin ingest --reading" in pdf_step
    assert "fin recast contracts" in pdf_step


def _archive_with(room: Path, *entries: tuple[zipfile.ZipInfo | str, bytes]) -> Path:
    room.mkdir()
    with zipfile.ZipFile(room / "data.zip", "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return room


def _refused(root: Path, room: Path) -> str | None:
    scan(str(room))
    (row,) = read_plan(root, "acme")
    assert (row.path, row.kind) == ("data.zip", "archive")
    assert not dataroom_dir(root, "acme").exists() or not any(dataroom_dir(root, "acme").iterdir())
    return row.reason


@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "/evil.txt", "C:/evil.txt"])
def test_an_entry_outside_the_archive_folder_is_refused(
    init_root: Path, tmp_path: Path, name: str
) -> None:
    room = _archive_with(tmp_path / "room", ("ok.txt", b"fine"), (name, b"bad"))
    assert _refused(init_root, room) == REASONS["archive_unsafe"][0]
    assert not (tmp_path / "evil.txt").exists()
    assert not (init_root / "dataroom" / "evil.txt").exists()
    assert not (init_root / "evil.txt").exists()


def test_a_link_entry_is_refused(init_root: Path, tmp_path: Path) -> None:
    link = zipfile.ZipInfo("link.txt")
    link.external_attr = 0o120777 << 16
    room = _archive_with(tmp_path / "room", (link, b"/etc/passwd"))
    assert _refused(init_root, room) == REASONS["archive_unsafe"][0]


def test_an_archive_over_the_limit_is_refused(init_root: Path, tmp_path: Path) -> None:
    config = init_root / "config.toml"
    text = config.read_text(encoding="utf-8").replace(
        "archive_limit_mb = 2048", "archive_limit_mb = 1"
    )
    config.write_text(text, encoding="utf-8")
    room = _archive_with(tmp_path / "room", ("big.bin", b"0" * (1024 * 1024 + 1)))
    assert _refused(init_root, room) == REASONS["archive_too_large"][0]


def test_an_archive_of_archives_shares_one_budget(init_root: Path, tmp_path: Path) -> None:
    config = init_root / "config.toml"
    text = config.read_text(encoding="utf-8").replace(
        "archive_limit_mb = 2048", "archive_limit_mb = 1"
    )
    config.write_text(text, encoding="utf-8")
    inner = tmp_path / "inner.zip"
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("part.bin", b"0" * (700 * 1024))
    other = tmp_path / "other.zip"
    with zipfile.ZipFile(other, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("part2.bin", b"1" * (700 * 1024))
    room = _archive_with(
        tmp_path / "room", ("a.zip", inner.read_bytes()), ("b.zip", other.read_bytes())
    )
    scan(str(room))
    plan = {r.path: r.reason for r in read_plan(init_root, "acme")}
    assert plan == {
        "data.zip": None,
        "data.zip/a.zip": None,
        "data.zip/a.zip/part.bin": REASONS["file_type"][0],
        "data.zip/b.zip": REASONS["archive_too_large"][0],
    }


def test_an_archive_refused_for_its_size_unpacks_once_the_limit_is_raised(
    init_root: Path, tmp_path: Path
) -> None:
    config = init_root / "config.toml"
    default = config.read_text(encoding="utf-8")
    config.write_text(default.replace("archive_limit_mb = 2048", "archive_limit_mb = 1"), "utf-8")
    room = _archive_with(tmp_path / "room", ("big.bin", b"0" * (1024 * 1024 + 1)))
    assert _refused(init_root, room) == REASONS["archive_too_large"][0]
    config.write_text(default, encoding="utf-8")
    scan(str(room))
    plan = {r.path: (r.reason, r.next_step) for r in read_plan(init_root, "acme")}
    assert plan == {"data.zip": (None, None), "data.zip/big.bin": REASONS["file_type"]}


@pytest.mark.parametrize(
    "entries",
    [[("a", b"file"), ("a/b.txt", b"under a file")], [("a/b.txt", b"x"), ("a", b"file over")]],
)
def test_a_file_entry_and_a_folder_entry_with_one_path_are_refused(
    init_root: Path, tmp_path: Path, entries: list[tuple[str, bytes]]
) -> None:
    room = _archive_with(tmp_path / "room", *entries)
    assert _refused(init_root, room) == REASONS["archive_unsafe"][0]


def test_a_damaged_archive_is_refused(init_root: Path, tmp_path: Path) -> None:
    room = tmp_path / "room"
    room.mkdir()
    (room / "data.zip").write_bytes(b"PK not really")
    assert _refused(init_root, room) == REASONS["archive_unreadable"][0]


def test_a_missing_folder_is_e814(init_root: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["dataroom", "scan", "acme", str(tmp_path / "none")])
    assert result.exit_code == 2
    assert "E814" in result.output


def test_a_folder_holding_the_data_folder_is_e814(init_root: Path) -> None:
    result = runner.invoke(app, ["dataroom", "scan", "acme", str(init_root.parent)])
    assert result.exit_code == 2
    assert "E814" in result.output


def test_plan_without_a_scan_is_e815(init_root: Path) -> None:
    result = runner.invoke(app, ["dataroom", "plan", "acme"])
    assert result.exit_code == 2
    assert "E815: acme has no data-room plan" in result.output

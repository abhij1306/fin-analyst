"""The fixed-asset register (fin.diligence.fixed_assets, SPEC-22 item 10): one more source kind read
with its column profile; its period is read like a trial balance's (E808), a later file of the
period supersedes, a row fin cannot use is E882, a rate change between registers is a finding, and
the views set its additions beside the cash flow's capex and the fixed-asset ledgers."""

import shutil
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from fin.audit.errors import FixedAssetRowInvalid, LayoutUnknown, SourcePeriodInvalid
from fin.audit.logger import Run
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence.sources import ingest_source
from fin.paths import company_db_path
from tests.qoe_fixtures import add_figures

D = Decimal
HEADERS = ["Asset Id", "Description", "Asset Class", "Date Put to Use", "Opening Cost",
           "Additions", "Disposals", "Depreciation for the Year", "Accumulated Depreciation",
           "Rate (%)", "Useful Life (Years)"]  # fmt: skip
PERIODS = {"FY24": "1-Apr-2023 to 31-Mar-2024", "FY25": "1-Apr-2024 to 31-Mar-2025"}
Row = list[Any]


def assets(period: str, server_rate: int = 25) -> list[Row]:
    added = datetime(2023, 6, 1) if period == "FY24" else datetime(2024, 7, 1)
    return [
        ["FA-1", "Rack servers", "Servers", datetime(2018, 4, 1), 300000, 0, 0, 0, 300000,
         server_rate, 4],
        ["FA-2", "Laptops", "Computers", datetime(2021, 4, 1), 800000, 0, 0, 200000, 600000, 25, 4],
        ["FA-3", "Workstations", "Computers", added, 0, 100000, 0, 25000, 25000, 25, 4],
    ]  # fmt: skip


def write_register(
    path: Path, period: str, rows: list[Row], headers: list[str] = HEADERS, text: str = ""
) -> Path:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Fixed Asset Register"
    for line in (
        "Acme Synthetic Private Limited",
        "Fixed Asset Register (Rs. in Rupees)",
        text or PERIODS[period],
    ):
        sheet.append([line])
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    sheet.append(["Total", None, None, None, 1, 1, 1, 1, 1, None, None])
    book.save(path)
    return path


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("assets") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(company_db_path(root, "acme"), "company")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def load(root: Path, path: Path) -> list[str]:
    run = Run("ingest", {}, root)
    return ingest_source(run, load_config(root), "acme", path, "fixed_assets", None).lines


def rows(root: Path, sql: str) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def test_a_register_loads_as_filed_with_sheet_and_row(root: Path, tmp_path: Path) -> None:
    data = assets("FY25")
    data[2][8] = None
    lines = load(root, write_register(tmp_path / "fa25.xlsx", "FY25", data))

    assert "(fixed_assets FY25, profile fixed_asset_register)" in lines[0]
    assert lines[1] == "fixed-asset register FY25: 3 assets in 2 classes"
    assert "1 assets have a blank" in lines[2]
    assert "not counted as 0" in lines[2]
    assert rows(root, 'SELECT sheet, "row", asset_id, accumulated, rate FROM fixed_asset_lines '
                'ORDER BY "row"') == [
        ("Fixed Asset Register", 5, "FA-1", D("300000.00"), D(25)),
        ("Fixed Asset Register", 6, "FA-2", D("600000.00"), D(25)),
        ("Fixed Asset Register", 7, "FA-3", None, D(25)),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("change", "match"),
    [((2, None), "no asset class"), ((3, "31/02/2024"), "is not a date")],
)
def test_a_row_fin_cannot_use_is_e882_and_nothing_loads(
    root: Path, tmp_path: Path, change: tuple[int, Any], match: str
) -> None:
    data = assets("FY25")
    data[1][change[0]] = change[1]
    source = write_register(tmp_path / "bad.xlsx", "FY25", data)
    with pytest.raises(FixedAssetRowInvalid, match=match) as raised:
        load(root, source)
    assert raised.value.code == "E882"
    assert rows(root, "SELECT count(*) FROM source_files") == [(0,)]


def test_no_profile_is_e807_and_a_period_outside_is_e808(root: Path, tmp_path: Path) -> None:
    other = ["Tag", *HEADERS[1:]]
    source = write_register(tmp_path / "other.xlsx", "FY25", assets("FY25"), other)
    with pytest.raises(LayoutUnknown):
        load(root, source)
    fy23 = "1-Apr-2022 to 31-Mar-2023"
    source = write_register(tmp_path / "fa23.xlsx", "FY24", assets("FY24"), text=fy23)
    with pytest.raises(SourcePeriodInvalid):
        load(root, source)


def test_a_rate_change_is_a_finding_and_a_later_file_supersedes(root: Path, tmp_path: Path) -> None:
    load(root, write_register(tmp_path / "fa24.xlsx", "FY24", assets("FY24")))
    lines = load(root, write_register(tmp_path / "fa25.xlsx", "FY25", assets("FY25", 40)))

    assert lines[-1].startswith("1 asset classes changed their rate or useful life")
    found = rows(root, "SELECT label, fin_printed, other_printed, other_file, status, "
                 "fin_value FROM findings WHERE check_name = 'fa_rate_change'")  # fmt: skip
    assert found == [("Servers", "rate 40; useful life 4", "rate 25; useful life 4", "fa24.xlsx",
                      "open", None)]  # fmt: skip

    again = assets("FY25", 40)
    again[0][1] = "Rack servers (sent again)"
    lines = load(root, write_register(tmp_path / "fa25b.xlsx", "FY25", again))
    assert "supersedes file_id 2" in lines[0]
    assert rows(root, "SELECT status FROM findings ORDER BY finding_id") == [
        ("superseded",), ("open",)]  # fmt: skip


def add_books(root: Path) -> None:
    """FY25 Ledger Vouchers moving a ledger confirmed to ppe_net: 120,000 in, 20,000 out."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (90, 1, 'ledger_vouchers', 'lv25.xlsx', 'x', 'x', 'FY25', "
            "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', 'loaded', 'r', now())"
        )
        for n, (debit, credit) in enumerate(((120000, 0), (0, 20000)), start=6):
            con.execute(
                "INSERT INTO ledger_entries VALUES (90, 'LV', ?, 'Computer Equipment', "
                "DATE '2024-07-01', 'Bank', 'Payment', ?, ?, ?, 'r')",
                [n, str(n), debit, credit],
            )
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, statement, side, run_id, "
            "changed_at) VALUES ('Computer Equipment', 'confirmed', 'ppe_net', 'balance_sheet', "
            "1, 'r', now())"
        )


def test_additions_beside_the_cash_flow_and_the_ledgers_and_a_missing_year(
    root: Path, tmp_path: Path
) -> None:
    add_figures(root)
    add_books(root)
    load(root, write_register(tmp_path / "fa25.xlsx", "FY25", assets("FY25")))

    found = rows(root, "SELECT period, register_additions, cash_flow_capex, ledger_debits, "
                 "ledger_movement, register_less_cash_flow, register_less_ledgers, note "
                 "FROM fa_additions ORDER BY period")  # fmt: skip
    assert found[0][:7] == ("FY24", None, D("100000.00"), None, None, None, None)
    assert "no fixed-asset register loaded for the period" in found[0][7]
    assert found[1] == ("FY25", D("100000.00"), D("150000.00"), D("120000.00"), D("100000.00"),
                        D("-50000.00"), D("-20000.00"), None)  # fmt: skip


def test_depreciation_capex_and_the_share_fully_depreciated(root: Path, tmp_path: Path) -> None:
    load(root, write_register(tmp_path / "fa25.xlsx", "FY25", assets("FY25")))

    found = rows(root, "SELECT gross_block, additions, depreciation, capex_to_depreciation, "
                 "fully_depreciated_cost, fully_depreciated_assets, fully_depreciated_share, "
                 "incomplete_assets FROM fa_depreciation")  # fmt: skip
    assert found == [(D("1200000.00"), D("100000.00"), D("225000.00"), D("0.444444"),
                      D("300000.00"), 1, D("0.250000"), 0)]  # fmt: skip

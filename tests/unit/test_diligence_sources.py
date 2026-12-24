"""Diligence source files (fin.diligence.sources): a synthetic Tally trial balance and Ledger
Vouchers load with sheet!row lineage and party names as filed (docs/decisions/README.md); what
cannot load is refused with its
code and nothing is loaded."""

from decimal import Decimal
from pathlib import Path

import pytest

from fin.audit.errors import (
    DuplicateFile,
    LayoutUnknown,
    PeriodsNotDetected,
    SourcePeriodInvalid,
)
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence.sources import ingest_source
from fin.findings import accept
from fin.paths import company_db_path
from tests.engagement_root import engagement_folder
from tests.helpers import rows
from tests.tally_fixtures import (
    BANK,
    CUSTOMERS,
    VENDORS,
    VOUCHERS,
    write_ledger_vouchers,
    write_trial_balance,
    write_unknown_layout,
)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with company acme and an open engagement for FY25, made once (creating a
    company database takes seconds): each test copies it."""
    return engagement_folder(tmp_path_factory.mktemp("template"))


def load(root: Path, path: Path, kind: str, profile: str | None = None) -> list[str]:
    run = Run("ingest", {}, root)
    return ingest_source(run, load_config(root), "acme", path, kind, profile).lines


def test_ledger_block_without_vouchers_counts_as_in_the_ledger_vouchers(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fin.diligence.tb_checks import _missing_from_vouchers

    monkeypatch.setitem(VOUCHERS, "Share Capital", [])
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    ledgers = [*CUSTOMERS, *VENDORS, "Software Sales", "Share Capital", "GST Payable"]
    ledgers += [BANK, "Rent", "Salaries"]

    lines = load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", ledgers), "ledger_vouchers")

    assert "every FY25 trial balance ledger is in it" in lines
    count = "SELECT count(*) FROM {} WHERE ledger = 'Share Capital'"
    assert rows(root, count.format("ledger_entries")) == [(0,)]
    assert rows(root, count.format("ledger_blocks")) == [(1,)]
    with connect(company_db_path(root, "acme")) as con:
        assert _missing_from_vouchers(con, 1, 2) == ([], 0)


def test_trial_balance_loads_with_lineage_and_parties_as_filed(root: Path, tmp_path: Path) -> None:
    lines = load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")

    assert lines[0] == (
        "loaded as source file_id 1 (trial_balance FY25, profile tally_trial_balance)"
    )
    assert lines[1] == "trial balance FY25: 10 ledgers in 9 groups, 0 findings"
    assert not any("mask" in line for line in lines)
    assert rows(
        root,
        "SELECT kind, period, period_start::VARCHAR, period_end::VARCHAR, basis, status, "
        "archive_path LIKE 'archive/acme/%.xlsx' FROM source_files",
    ) == [("trial_balance", "FY25", "2024-04-01", "2025-03-31", "audited", "loaded", True)]
    ledgers = rows(
        root,
        'SELECT "row", group_name, parent_group, ledger, closing_debit - closing_credit '
        "FROM trial_balance WHERE row_type = 'ledger' AND group_name IN "
        "('Sundry Debtors', 'Sundry Creditors', 'Capital Account') ORDER BY \"row\"",
    )
    assert ledgers == [
        (7, "Capital Account", None, "Share Capital", Decimal("-500000.00")),
        (10, "Sundry Creditors", "Current Liabilities", VENDORS[0], Decimal("-120000.00")),
        (11, "Sundry Creditors", "Current Liabilities", VENDORS[1], Decimal("-60000.00")),
        (16, "Sundry Debtors", "Current Assets", CUSTOMERS[0], Decimal("200000.00")),
        (17, "Sundry Debtors", "Current Assets", CUSTOMERS[1], Decimal("100000.00")),
    ]
    assert rows(root, "SELECT DISTINCT sheet FROM trial_balance") == [("Trial Balance",)]
    assert rows(
        root, 'SELECT row_type, group_name, parent_group FROM trial_balance WHERE "row" = 15'
    ) == [("group", "Sundry Debtors", "Current Assets")]
    assert rows(root, "SELECT count(*) FROM mask_values") == [(0,)]


def test_ledger_vouchers_take_the_ledger_from_the_block_as_filed(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    ledgers = [CUSTOMERS[0], "Software Sales", VENDORS[0], "Neem Consulting", "Rent"]

    lines = load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", ledgers), "ledger_vouchers")

    assert lines[1] == "ledger vouchers FY25: 7 lines in 5 ledgers"
    assert lines[2] == "1 ledgers not in the FY25 trial balance: Neem Consulting"
    assert lines[3] == (
        "6 trial balance ledgers are missing from it (ask for the Ledger Vouchers export with all "
        f"ledgers): Share Capital, {VENDORS[1]}, GST Payable, {CUSTOMERS[1]}, Axis Bank Current "
        "Account and 1 more"
    )
    entries = rows(
        root,
        'SELECT "row", ledger, entry_date::VARCHAR, particulars, voucher_type, voucher_no, '
        'debit - credit FROM ledger_entries ORDER BY "row"',
    )
    assert entries[:3] == [
        (7, CUSTOMERS[0], "2024-05-12", "Software Sales", "Sales", "101", Decimal("500000.00")),
        (8, CUSTOMERS[0], "2024-05-30", BANK, "Receipt", "7", Decimal("-300000.00")),
        (12, "Software Sales", "2024-05-12", CUSTOMERS[0], "Sales", "101", Decimal("-500000.00")),
    ]
    assert rows(root, "SELECT DISTINCT sheet FROM ledger_entries") == [("Ledger Vouchers",)]
    assert len(entries) == sum(len(VOUCHERS[name]) for name in ledgers)
    assert ("Neem Consulting",) in rows(root, "SELECT DISTINCT ledger FROM ledger_entries")
    assert rows(root, "SELECT count(*) FROM mask_values") == [(0,)]


def test_a_group_not_equal_to_its_ledgers_is_a_finding(root: Path, tmp_path: Path) -> None:
    lines = load(root, write_trial_balance(tmp_path / "tb.xlsx", plant=True), "trial_balance")

    assert lines[1].endswith("1 findings")
    assert rows(
        root,
        "SELECT doc_id, file_id, check_name, label, fin_value, other_value, difference, "
        "fin_source, status FROM findings",
    ) == [
        (None, 1, "tb_group_sum", "Sundry Debtors", Decimal("310000.00"), Decimal("300000.00"),
         Decimal("-10000.00"), "Trial Balance!15", "open"),
    ]  # fmt: skip
    assert rows(root, 'SELECT closing_debit FROM trial_balance WHERE "row" = 15') == [
        (Decimal("310000.00"),)
    ]


def test_a_groups_only_trial_balance_loads_its_groups_with_a_finding(
    root: Path, tmp_path: Path
) -> None:
    path = write_trial_balance(tmp_path / "tb.xlsx", groups_only=True)

    load(root, path, "trial_balance")

    assert rows(root, "SELECT DISTINCT row_type FROM trial_balance") == [("group",)]
    sql = "SELECT finding, message FROM findings WHERE check_name = 'not_read'"
    [(finding, message)] = rows(root, sql)
    assert finding == "groups_only"
    assert "Detailed mode" in message


def test_an_unknown_layout_lists_the_header_lines_and_no_data(root: Path, tmp_path: Path) -> None:
    with pytest.raises(LayoutUnknown) as error:
        load(root, write_unknown_layout(tmp_path / "x.xlsx"), "trial_balance")

    message = str(error.value)
    assert message.startswith("E807: x.xlsx: no trial_balance column profile matches its headers")
    assert "row 1: Account balances / row 2: Account | Balance" in message
    assert CUSTOMERS[0] not in message


def test_e807_never_lists_a_ledger_block_heading(root: Path, tmp_path: Path) -> None:
    lv = write_ledger_vouchers(tmp_path / "lv.xlsx", [CUSTOMERS[0]])
    with pytest.raises(LayoutUnknown) as error:
        load(root, lv, "trial_balance")
    assert "row 4: Date | Particulars | Vch Type | Vch No. | Debit | Credit" in str(error.value)
    assert CUSTOMERS[0] not in str(error.value)

    titled = write_unknown_layout(tmp_path / "x.xlsx", title=f"Ledger: {CUSTOMERS[0]}")
    with pytest.raises(LayoutUnknown) as error:
        load(root, titled, "trial_balance")
    assert f"row 1: Ledger: {CUSTOMERS[0]} / row 2: Account | Balance" in str(error.value)


def test_a_voucher_row_whose_date_cannot_be_read_is_left_out_with_a_finding(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    path = write_ledger_vouchers(tmp_path / "lv.xlsx", ["Rent"], date_text="05/05/2024")

    load(root, path, "ledger_vouchers")

    assert rows(root, 'SELECT count(*) FROM ledger_entries WHERE "row" = 7') == [(0,)]
    sql = "SELECT label, message, fin_printed FROM findings WHERE check_name = 'not_read'"
    [(label, message, printed), no_rows] = rows(root, sql + " ORDER BY finding_id")
    assert no_rows[0] == "lv.xlsx"
    assert "no voucher line" in no_rows[1]
    assert label == "Ledger Vouchers!7"
    assert "Ledger Vouchers!7: a row with amounts but no date" in message
    assert "05/05/2024" in printed


def test_an_unknown_profile_is_e807(root: Path, tmp_path: Path) -> None:
    path = write_trial_balance(tmp_path / "tb.xlsx")
    with pytest.raises(LayoutUnknown, match="no column profile 'nope'"):
        load(root, path, "trial_balance", "nope")
    with pytest.raises(LayoutUnknown, match="reads ledger_vouchers, not trial_balance"):
        load(root, path, "trial_balance", "tally_ledger_vouchers")


def test_a_period_outside_the_engagement_is_refused(root: Path, tmp_path: Path) -> None:
    path = write_trial_balance(tmp_path / "tb.xlsx", period="1-Apr-2023 to 31-Mar-2024")
    with pytest.raises(
        SourcePeriodInvalid, match=r"\(the fiscal year FY24\), which is not a period"
    ):
        load(root, path, "trial_balance")
    stub = write_trial_balance(tmp_path / "stub.xlsx", period="1-Apr-2024 to 30-Sep-2024")
    with pytest.raises(SourcePeriodInvalid, match="not a full fiscal year"):
        load(root, stub, "trial_balance")
    assert rows(root, "SELECT count(*) FROM source_files") == [(0,)]


def test_ledger_vouchers_before_the_trial_balance_load_unchecked_and_say_so(
    root: Path, tmp_path: Path
) -> None:
    lines = load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", ["Rent"]), "ledger_vouchers")

    assert not any("trial balance ledger" in line for line in lines)
    assert rows(root, "SELECT count(*) > 0 FROM ledger_entries") == [(True,)]
    assert "no FY25 trial balance is loaded" in " ".join(lines)
    assert "`fin reconcile acme` compares them once it is" in " ".join(lines)
    assert rows(root, "SELECT count(*) FROM findings WHERE check_name = 'not_read'") == [(0,)]
    assert rows(root, "SELECT status FROM source_files") == [("loaded",)]


def test_the_same_file_twice_is_refused_and_a_new_one_supersedes(
    root: Path, tmp_path: Path
) -> None:
    first = write_trial_balance(tmp_path / "tb.xlsx", plant=True)
    load(root, first, "trial_balance")
    with pytest.raises(DuplicateFile):
        load(root, first, "trial_balance")

    lines = load(root, write_trial_balance(tmp_path / "tb2.xlsx"), "trial_balance")

    assert lines[0].endswith("; supersedes file_id 1")
    assert rows(root, "SELECT file_id, status, superseded_by FROM source_files ORDER BY 1") == [
        (1, "superseded", 2),
        (2, "loaded", None),
    ]
    assert rows(root, "SELECT status FROM findings") == [("superseded",)]
    with pytest.raises(DuplicateFile, match="already loaded as source file_id 1"):
        load(root, first, "trial_balance")


def test_accepting_a_source_file_finding_reports_the_file(root: Path, tmp_path: Path) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx", plant=True), "trial_balance")

    out = accept(Run("findings accept", {}, root), "acme", [1])

    assert out == [{"file_id": 1, "file": "tb.xlsx", "open": 0, "status": "loaded"}]
    assert rows(root, "SELECT status FROM findings") == [("accepted",)]


def test_a_held_file_supersedes_nothing_until_its_findings_are_accepted(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "a.xlsx"), "trial_balance")
    held = load(root, write_trial_balance(tmp_path / "b.xlsx", unit=""), "trial_balance")

    assert held[0].startswith("held as source file_id 2 (trial_balance FY25")
    status = "SELECT file_id, status FROM source_files ORDER BY file_id"
    assert rows(root, status) == [(1, "loaded"), (2, "held")]
    loaded = "SELECT DISTINCT file_id FROM trial_balance t JOIN source_files s USING (file_id) "
    assert rows(root, loaded + "WHERE s.status = 'loaded'") == [(1,)]
    [(finding_id,)] = rows(root, "SELECT finding_id FROM findings WHERE check_name = 'not_read'")

    [released] = accept(Run("findings accept", {}, root), "acme", [finding_id])

    assert (released["file_id"], released["status"]) == (2, "loaded")
    assert rows(root, status) == [(1, "superseded"), (2, "loaded")]


def test_an_export_whose_year_overlaps_a_defined_one_is_held_until_accepted(
    root: Path, tmp_path: Path
) -> None:
    long = write_trial_balance(tmp_path / "tb15.xlsx", period="1-Jan-2024 to 31-Mar-2025")
    load(root, long, "trial_balance")
    years = "SELECT period_start::VARCHAR, period_end::VARCHAR, source, doc_id FROM defined_years"
    assert rows(root, years) == [("2024-01-01", "2025-03-31", "tb15.xlsx", None)]

    held = load(root, write_trial_balance(tmp_path / "tb12.xlsx"), "trial_balance")

    assert held[0].startswith("held as source file_id 2 (trial_balance FY25"), held
    assert any(line.startswith("E411 it states a year from 2024-04-01") for line in held), held
    conflicts = "SELECT finding_id, file_id, code, status, other_file FROM findings "
    conflicts += "WHERE check_name = 'period_conflict'"
    [(finding_id, *finding)] = rows(root, conflicts)
    assert finding == [2, "E411", "open", "tb15.xlsx"]
    assert rows(root, years) == [("2024-01-01", "2025-03-31", "tb15.xlsx", None)]

    [released] = accept(Run("findings accept", {}, root), "acme", [finding_id])

    assert (released["file_id"], released["status"]) == (2, "loaded")
    assert rows(root, "SELECT file_id, status FROM source_files ORDER BY 1") == [
        (1, "superseded"),
        (2, "loaded"),
    ]
    assert rows(root, years) == [("2024-04-01", "2025-03-31", "tb12.xlsx", None)]
    assert rows(root, "SELECT period_start::VARCHAR FROM fiscal_periods WHERE period = 'FY25'") == [
        ("2024-04-01",)
    ]


def test_accepting_an_export_year_that_moves_another_loaded_file_is_refused(
    root: Path, tmp_path: Path
) -> None:
    long_period = "1-Jan-2024 to 31-Mar-2025"
    long = write_trial_balance(tmp_path / "tb15.xlsx", period=long_period)
    load(root, long, "trial_balance")
    vouchers = write_ledger_vouchers(tmp_path / "lv.xlsx", ["Rent"], period=long_period)
    load(root, vouchers, "ledger_vouchers")
    load(root, write_trial_balance(tmp_path / "tb12.xlsx"), "trial_balance")
    [(finding_id,)] = rows(
        root, "SELECT finding_id FROM findings WHERE check_name = 'period_conflict'"
    )

    run = Run("findings accept", {}, root)

    with pytest.raises(PeriodsNotDetected, match=r"would leave rows in no period: lv.xlsx"):
        accept(run, "acme", [finding_id])

    assert rows(root, "SELECT status FROM findings WHERE check_name = 'period_conflict'") == [
        ("open",)
    ]

"""A Tally trial balance as fin reads it (fin.diligence.tally): what is its own nesting and not the
company's difference, a group with no ledgers, the opening balances and a Dr/Cr column; and a file
read again while its first reading is held."""

from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

from fin.actor import USER
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence.engagement import require_open
from fin.diligence.sources import ingest_source
from fin.ingest_read import GivenUnit
from fin.paths import company_db_path
from fin.reconcile.gl_vs_tb import gl_vs_tb
from tests.engagement_root import engagement_folder
from tests.helpers import rows

TITLE = [["Acme Synthetic Private Limited (Rs. in Rupees)"], ["1-Apr-24 to 31-Mar-25"]]
SIDES = [[None, "Closing Balance", None], ["Particulars", "Debit", "Credit"]]
OPENED = [
    [None, "Opening Balance", None, "Transactions", None, "Closing Balance", None],
    ["Particulars", "Debit", "Credit", "Debit", "Credit", "Debit", "Credit"],
]
LEDGERS = "SELECT ledger, group_name, parent_group FROM trial_balance WHERE row_type = 'ledger'"
CHECKS = "SELECT label, difference FROM findings WHERE check_name = 'tb_group_sum'"
GROUP, SUB, LEDGER = (0, True), (2, True), (4, False)
Line = tuple[tuple[int, bool], list[Any]]
NESTED: list[Line] = [
    (GROUP, ["Current Liabilities", None, 700]),
    (SUB, ["Duties & Taxes", None, 300]),
    (LEDGER, ["GST Payable", None, 200]),
    (LEDGER, ["TDS Payable", None, 100]),
    (LEDGER, ["Salary Payable", None, 400]),
    (GROUP, ["Current Assets", 900, None]),
    (SUB, ["Sundry Debtors", 900, None]),
    (GROUP, ["Sales Accounts", None, 200]),
    (LEDGER, ["Sales", None, 200]),
]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_folder(tmp_path)


def write(path: Path, head: list[list[Any]], lines: list[Line]) -> Path:
    book = Workbook()
    sheet = book.worksheets[0]
    for cells in [*TITLE, *head]:
        sheet.append(cells)
    for at in range(1, len(head[0])):
        if head[0][at] and not head[0][at + 1 : at + 2][:1][0]:
            sheet.merge_cells(start_row=3, start_column=at + 1, end_row=3, end_column=at + 2)
    for (indent, bold), cells in lines:
        sheet.append(cells)
        name = sheet.cell(sheet.max_row, 1)
        name.alignment, name.font = Alignment(indent=indent), Font(bold=bold)
    book.save(path)
    return path


def load(root: Path, path: Path, given: GivenUnit | None = None) -> Any:
    config = load_config(root)
    return ingest_source(
        Run("ingest", {}, root), config, "acme", path, "trial_balance", None, given=given
    )


def test_a_ledger_printed_after_a_groups_own_is_outside_it_and_no_finding(
    root: Path, tmp_path: Path
) -> None:
    load(root, write(tmp_path / "tb.xlsx", SIDES, NESTED))

    assert rows(root, LEDGERS + " AND ledger LIKE '%Payable' ORDER BY row") == [
        ("GST Payable", "Duties & Taxes", "Current Liabilities"),
        ("TDS Payable", "Duties & Taxes", "Current Liabilities"),
        ("Salary Payable", "Current Liabilities", None),
    ]
    assert rows(root, CHECKS) == []


def test_a_group_with_a_balance_and_no_ledger_is_one_line_of_its_name(
    root: Path, tmp_path: Path
) -> None:
    said = load(root, write(tmp_path / "tb.xlsx", SIDES, NESTED)).lines

    found = rows(root, LEDGERS + " AND closing_debit = 900")
    assert found == [("Sundry Debtors", "Sundry Debtors", "Current Assets")]
    assert any(line.endswith("each one line of its name: Sundry Debtors") for line in said)
    assert rows(root, "SELECT * FROM findings WHERE check_name = 'tb_unbalanced'") == []


def test_groups_with_no_ledger_one_after_another_are_each_a_line(
    root: Path, tmp_path: Path
) -> None:
    lines = [*NESTED]
    lines[6:7] = [(SUB, ["Sundry Debtors", 600, None]), (SUB, ["Deposits", 300, None])]
    load(root, write(tmp_path / "tb.xlsx", SIDES, lines))

    found = rows(root, LEDGERS + " AND closing_debit > 0 ORDER BY row")
    assert [line[0] for line in found] == ["Sundry Debtors", "Deposits"]
    assert rows(root, CHECKS) == []


def test_a_gap_no_last_ledger_explains_is_the_companys_and_a_finding(
    root: Path, tmp_path: Path
) -> None:
    lines = [*NESTED]
    lines[1] = (SUB, ["Duties & Taxes", None, 310])
    load(root, write(tmp_path / "tb.xlsx", SIDES, lines))

    assert rows(root, LEDGERS + " AND ledger = 'Salary Payable'") == [
        ("Salary Payable", "Duties & Taxes", "Current Liabilities")
    ]
    assert rows(root, CHECKS) == [("Duties & Taxes", D(-390))]


def test_an_export_with_no_nesting_keeps_its_groups(root: Path, tmp_path: Path) -> None:
    flat = [((0, bold), cells) for (_, bold), cells in NESTED]
    load(root, write(tmp_path / "tb.xlsx", SIDES, flat))

    found = rows(root, LEDGERS + " ORDER BY row")
    assert [name for name, *_ in found] == ["GST Payable", "TDS Payable", "Salary Payable", "Sales"]


def test_a_dr_cr_column_gives_the_side(root: Path, tmp_path: Path) -> None:
    head = [["", "", ""], ["Particulars", "Closing Balance", "Dr/Cr"]]
    lines = [(LEDGER, ["Cash", 500, "Dr"]), (LEDGER, ["Share Capital", 500, "Cr"])]
    load(root, write(tmp_path / "tb.xlsx", head, lines))

    balances = "SELECT ledger, closing_debit, closing_credit FROM trial_balance ORDER BY row"
    assert rows(root, balances) == [("Cash", 500, 0), ("Share Capital", 0, 500)]
    assert rows(root, "SELECT * FROM findings WHERE finding = 'no_credit'") == []


def openings(root: Path) -> list[tuple[Any, ...]]:
    return rows(
        root,
        "SELECT ledger, opening_debit, opening_credit FROM trial_balance ORDER BY file_id, row",
    )


def test_one_opening_column_takes_its_side_from_the_format_and_keeps_nil(
    root: Path, tmp_path: Path
) -> None:
    head = [["", "", ""], ["Particulars", "Opening Balance", "Closing Balance"]]
    lines = [(LEDGER, ["Cash", 500, "500 Dr"]), (LEDGER, ["Capital", 500, "500 Cr"])]
    path = write(tmp_path / "tb.xlsx", head, lines)
    book = load_workbook(path)
    book.worksheets[0]["B6"].number_format = '0.00" Cr"'
    book.save(path)
    load(root, path)
    assert openings(root) == [("Cash", 500, 0), ("Capital", 0, 500)]

    nil = [(kind, [name, 0, closing]) for kind, (name, _, closing) in lines]
    load(root, write(tmp_path / "nil.xlsx", head, nil))
    assert openings(root)[-2:] == [("Cash", 0, 0), ("Capital", 0, 0)]


def test_opening_balances_are_the_start_of_the_movement(root: Path, tmp_path: Path) -> None:
    lines = [
        (LEDGER, ["Debtors", 1000, None, 700, 300, 1400, None]),
        (LEDGER, ["Share Capital", None, 1000, None, None, None, 1000]),
        (LEDGER, ["Sales", None, None, None, 700, None, 700]),
        (LEDGER, ["Cash", None, None, 300, None, 300, None]),
        (LEDGER, ["Grand Total", 1000, 1000, 1000, 1000, 1700, 1700]),
    ]
    load(root, write(tmp_path / "tb.xlsx", OPENED, lines))

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO source_files (engagement_id, kind, file_name, sha256, archive_path, "
            "period, period_start, period_end, basis, profile, status, run_id, ingested_at) "
            "SELECT engagement_id, 'ledger_vouchers', 'lv.xlsx', 'x', 'x', period, period_start, "
            "period_end, basis, profile, 'loaded', 'r', now() FROM source_files"
        )
        for row, (ledger, debit, credit) in enumerate(
            [("Debtors", 700, 300), ("Sales", 0, 650), ("Cash", 300, 0)], start=1
        ):
            con.execute(
                "INSERT INTO ledger_entries VALUES (2, 'LV', ?, ?, '2024-06-30', NULL, 'Sales', "
                "'1', ?, ?, 'r', NULL, NULL)",
                [row, ledger, debit, credit],
            )
        con.execute(
            "UPDATE ledger_accounts SET status = 'confirmed', side = 1, account = 'revenue', "
            "statement = CASE WHEN ledger = 'Sales' THEN 'profit_and_loss' "
            "ELSE 'balance_sheet' END"
        )
        lines_ = gl_vs_tb(con, "acme", require_open(con, "acme"), "FY25").lines

    assert [(x["key"], x["kind"], x["left_amount"], x["right_amount"]) for x in lines_] == [
        ("Cash", "matched", D(300), D(300)),
        ("Debtors", "matched", D(400), D(400)),
        ("Sales", "difference", D(-650), D(-700)),
        ("Share Capital", "right_only", None, D(0)),
    ]


def test_a_second_held_reading_replaces_the_first_and_its_findings(
    root: Path, tmp_path: Path
) -> None:
    lines = [(LEDGER, ["Cash", 500]), (LEDGER, ["Share Capital", 500])]
    head = [[None, None], ["Particulars", "Closing Balance"]]
    path = write(tmp_path / "tb.xlsx", head, lines)
    first = load(root, path)
    second = load(root, path, GivenUnit("rupees", USER))

    assert first.held and second.held
    states = rows(root, "SELECT file_id, status FROM source_files ORDER BY file_id")
    assert states == [(1, "superseded"), (2, "held")]
    assert rows(root, "SELECT DISTINCT file_id FROM findings WHERE status = 'open'") == [(2,)]

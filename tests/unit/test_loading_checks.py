"""Checks that hold a workbook's figures or name what was not read (second test round, ST-1, ST-2,
ST-3, ST-7): a sheet repeating a statement, a unit line in another currency, a dated column whose
header is not a period end, and the cash flow's profit before tax against the P&L's."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.audit.errors import FinError
from fin.cli import app
from fin.db.conn import connect
from fin.extract.excel import extract_workbook
from fin.extract.units import other_currency
from fin.paths import company_db_path
from fin.ui.file_rows import file_rows

runner = CliRunner()
HEADER = ["Particulars", "Note No.", "31.03.2025", "31.03.2024"]


def workbook(path: Path, *sheets: tuple[str, list[list[object]], bool]) -> Path:
    book = Workbook()
    book.remove(book.worksheets[0])
    for title, rows, hidden in sheets:
        sheet = book.create_sheet(title)
        if hidden:
            sheet.sheet_state = "hidden"
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def pnl(revenue: int, unit: str = "(₹ in Lakhs)", header: list[object] | None = None):
    return [
        ["Statement of Profit and Loss"],
        [unit],
        header or HEADER,
        ["Revenue from operations", "21", revenue, 80],
        ["Other income", "22", 10, 10],
        ["Total income", None, revenue + 10, 90],
        ["Total expenses", None, 60, 50],
        ["Profit before tax", None, revenue - 50, 40],
    ]


def test_a_hidden_sheet_repeating_the_pnl_is_not_read_and_is_named(tmp_path: Path) -> None:
    path = workbook(
        tmp_path / "fs.xlsx",
        ("Profit and Loss (old)", pnl(200), True),
        ("Profit and Loss", pnl(100), False),
    )

    found = extract_workbook(path)

    revenue = [(v.sheet, v.period_end, v.rupees) for v in found.values if v.label.startswith("Rev")]
    assert revenue == [
        ("Profit and Loss", date(2025, 3, 31), Decimal("10000000.00")),
        ("Profit and Loss", date(2024, 3, 31), Decimal("8000000.00")),
    ]
    [held] = found.held
    assert (held.sheet, held.error.code) == ("Profit and Loss (old)", "E208")
    assert held.error.message == (
        "fs.xlsx sheet 'Profit and Loss (old)' (a hidden sheet): its profit_and_loss for "
        "2024-03-31, 2025-03-31 repeats sheet 'Profit and Loss'; those columns were not read"
    )


def test_a_second_visible_sheet_gives_only_the_periods_the_first_did_not(tmp_path: Path) -> None:
    older = pnl(100, header=["Particulars", "Note No.", "31.03.2024", "31.03.2023"])
    path = workbook(tmp_path / "fs.xlsx", ("P&L FY25", pnl(100), False), ("P&L FY24", older, False))

    found = extract_workbook(path)

    periods = sorted({(v.sheet, v.period_end) for v in found.values})
    assert periods == [
        ("P&L FY24", date(2023, 3, 31)),
        ("P&L FY25", date(2024, 3, 31)),
        ("P&L FY25", date(2025, 3, 31)),
    ]
    assert [(h.sheet, h.error.code) for h in found.held] == [("P&L FY24", "E208")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(USD in Millions)", "USD"),
        ("(US$ in thousands)", "US$"),
        ("Amounts in EUR", "EUR"),
        ("($ in millions)", "$"),
        ("(₹ in Lakhs)", None),
        ("(Rs. in Crores)", None),
        ("All amounts in INR thousands", None),
    ],
)
def test_other_currency(text: str, expected: str | None) -> None:
    assert other_currency(text) == expected


def test_a_unit_line_in_dollars_is_refused_not_held_for_a_unit(tmp_path: Path) -> None:
    path = workbook(
        tmp_path / "usd.xlsx", ("Profit and Loss", pnl(100, "(USD in Millions)"), False)
    )

    with pytest.raises(FinError) as caught:
        extract_workbook(path, unit="lakh")

    assert caught.value.code == "E203"
    assert caught.value.message == (
        "usd.xlsx sheet 'Profit and Loss': the unit line '(USD in Millions)' names USD, not "
        "rupees; fin stores rupees and does not convert currencies. Nothing loaded"
    )
    assert (caught.value.context or {}).get("question") is None


def test_a_dated_column_that_is_not_a_period_end_is_named_not_dropped(tmp_path: Path) -> None:
    header = ["Particulars", "Note No.", "As at 15-Mar-2025", "As at 31-Mar-2024"]
    path = workbook(tmp_path / "odd.xlsx", ("Profit and Loss", pnl(100, header=header), False))

    found = extract_workbook(path)

    assert sorted({v.period_end for v in found.values}) == [date(2024, 3, 31)]
    [held] = found.held
    assert (held.sheet, held.error.code) == ("Profit and Loss", "E202")
    assert held.error.message == (
        "odd.xlsx sheet 'Profit and Loss' column C: its header 'As at 15-Mar-2025' is not a "
        "period end (the last day of a month); its 5 figures were not read"
    )


def test_a_file_in_another_currency_is_not_offered_a_unit_on_files(
    root: Path, tmp_path: Path
) -> None:
    path = workbook(
        tmp_path / "usd.xlsx", ("Profit and Loss", pnl(100, "(USD in Millions)"), False)
    )

    out = runner.invoke(app, ["ingest", "acme", str(path)]).output

    assert "failed (E203" in out, out
    [row] = file_rows(root, "acme", [])
    assert (row["file"], row["state"], row["code"], row["units"]) == (
        "usd.xlsx",
        "failed",
        "E203",
        [],
    )
    assert row["next"].text.startswith("The file's figures are in another currency")


@pytest.fixture
def root(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    assert runner.invoke(app, ["init"]).exit_code == 0
    return data_root


def test_a_pnl_slip_against_the_cash_flows_profit_before_tax_holds_the_document(
    root: Path, tmp_path: Path
) -> None:
    cash_flow = [
        ["Cash Flow Statement"],
        ["(₹ in Lakhs)"],
        HEADER,
        ["Profit before tax", None, 50, 4],
    ]
    path = workbook(
        tmp_path / "fs.xlsx", ("Profit and Loss", pnl(100), False), ("Cash Flow", cash_flow, False)
    )

    out = runner.invoke(app, ["ingest", "acme", str(path)]).output

    assert "held as doc_id 1 version 1" in out, out
    assert "; basis not stated (audited or provisional)" in out, out
    with connect(company_db_path(root, "acme")) as con:
        findings = con.execute(
            "SELECT code, period, label, fin_value, other_value, fin_source, other_source "
            "FROM findings ORDER BY finding_id"
        ).fetchall()
    assert findings == [
        (
            "E410",
            "FY24",
            "cf_pbt vs pbt",
            Decimal("400000.00"),
            Decimal("4000000.00"),
            "Cash Flow!D4",
            "Profit and Loss!D8",
        )
    ]

"""Financial years as the company defines them (fin.periods): a fifteen-month first year, a change
of year end from December to March, and a bank statement across 31 March split by date."""

from datetime import date
from pathlib import Path

from openpyxl import Workbook
from typer.testing import CliRunner

from fin.audit.logger import Run
from fin.cli import app
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence.bank import ingest_bank
from fin.metrics.missing import not_computed
from fin.paths import company_db_path
from fin.periods import Calendar
from tests.bank_fixtures import header_lines, table
from tests.engagement_root import engagement_folder
from tests.helpers import rows_in

runner = CliRunner()
APRIL = 4


def years(cal: Calendar, first: int, last: int) -> list[tuple[str, date, date, int, str | None]]:
    return [
        (y.period, y.start, y.end, y.months, y.prior)
        for y in cal.years
        if first <= y.end.year <= last
    ]


def test_a_fifteen_month_first_year_is_one_year_with_no_comparable_prior() -> None:
    cal = Calendar(APRIL, [(date(2023, 1, 1), date(2024, 3, 31))])

    assert years(cal, 2022, 2026) == [
        ("FY22", date(2022, 1, 1), date(2022, 12, 31), 12, "FY21"),
        ("FY24", date(2023, 1, 1), date(2024, 3, 31), 15, None),
        ("FY25", date(2024, 4, 1), date(2025, 3, 31), 12, None),
        ("FY26", date(2025, 4, 1), date(2026, 3, 31), 12, "FY25"),
    ]
    assert cal.by_label["FY25"].previous == "FY24"
    assert "FY24-Q1" not in cal.by_label
    assert cal.by_label["FY25-Q1"].quarter_before is None
    assert cal.by_label["FY26-Q1"].prior == "FY25-Q1"


def test_a_change_of_year_end_from_december_to_march_leaves_a_short_year() -> None:
    cal = Calendar(
        APRIL, [(date(2023, 1, 1), date(2023, 12, 31)), (date(2024, 4, 1), date(2025, 3, 31))]
    )

    assert years(cal, 2022, 2026) == [
        ("FY22", date(2022, 1, 1), date(2022, 12, 31), 12, "FY21"),
        ("FY23", date(2023, 1, 1), date(2023, 12, 31), 12, "FY22"),
        ("FY24", date(2024, 1, 1), date(2024, 3, 31), 3, None),
        ("FY25", date(2024, 4, 1), date(2025, 3, 31), 12, None),
        ("FY26", date(2025, 4, 1), date(2026, 3, 31), 12, "FY25"),
    ]
    assert cal.fiscal_year(date(2024, 2, 15)) == "FY24"
    assert cal.part(date(2023, 6, 30), 6).period == "FY23-H1"


def statements(path: Path, header: str, revenue: int, prior: tuple[str, int] | None) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "Profit and Loss"
    heads = ["Particulars", "Note", header, *([prior[0]] if prior else [])]
    lines = [["Statement of Profit and Loss"], ["(₹ in Lakhs)"], heads]
    lines.append(["Revenue from operations", None, revenue, *([prior[1]] if prior else [])])
    for line in lines:
        sheet.append(line)
    book.save(path)
    return path


def ingest(*args: str) -> str:
    result = runner.invoke(app, ["ingest", "acme", *args])
    return f"exit {result.exit_code}\n{result.output}"


def test_a_fifteen_month_year_loads_as_defined_and_growth_says_not_comparable(
    init_root: Path, tmp_path: Path
) -> None:
    first = statements(tmp_path / "fy24.xlsx", "Fifteen months ended 31.03.2024", 1500, None)
    second = statements(
        tmp_path / "fy25.xlsx",
        "Year ended 31.03.2025",
        1400,
        ("Fifteen months ended 31.03.2024", 1500),
    )

    for path in (first, second):
        out = ingest(str(path))
        assert "loaded" in out and "failed 0" in out, out

    db = company_db_path(init_root, "acme")
    assert rows_in(
        init_root, "acme", "SELECT period_start, period_end, source FROM defined_years"
    ) == [(date(2023, 1, 1), date(2024, 3, 31), "fy24.xlsx")]
    assert rows_in(
        init_root,
        "acme",
        "SELECT DISTINCT period, period_months, period_end FROM current_facts ORDER BY period",
    ) == [("FY24", 15, date(2024, 3, 31)), ("FY25", 12, date(2025, 3, 31))]
    with connect(db) as con:
        message = not_computed(con, "acme", "revenue_growth", "FY25", "standalone")
    assert message == (
        "Revenue growth not computed for FY25 standalone: not comparable: FY24 is 15 months, "
        "FY25 12 months"
    )
    listed = runner.invoke(app, ["period", "list", "acme"]).output
    assert (
        "FY24  2023-01-01 to 2024-03-31  15 months  prior none comparable  defined by fy24.xlsx"
        in (listed)
    )


def test_a_year_that_overlaps_a_defined_one_is_not_read(init_root: Path, tmp_path: Path) -> None:
    ingest(str(statements(tmp_path / "fy24.xlsx", "Fifteen months ended 31.03.2024", 1500, None)))

    out = ingest(str(statements(tmp_path / "cy23.xlsx", "Year ended 31.12.2023", 1200, None)))

    assert "E202" in out, out
    assert "overlaps the year defined from 2023-01-01 to 2024-03-31" in out


def test_a_bank_statement_across_31_march_splits_by_date(tmp_path: Path) -> None:
    root = engagement_folder(tmp_path)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE engagement SET periods = 'FY24,FY25'")
    book = Workbook()
    sheet = book.active
    sheet.title = "Statement"
    start, end = date(2024, 3, 15), date(2024, 4, 15)
    for line in header_lines("icici", "123456789012", "INR", start, end, 100000, 130000):
        sheet.append([line])
    sheet.append(table("icici", 2024, 3, 100000, [], "INR")[0])
    for n, (day, credit) in enumerate(((date(2024, 3, 20), 10000), (date(2024, 4, 5), 20000)), 1):
        when = day.strftime("%d/%m/%Y")
        sheet.append([n, when, when, f"REF{n}", "NEFT", None, credit, 100000 + 10000 * n * n])
    book.save(tmp_path / "s.xlsx")
    config = load_config(root)

    loaded = ingest_bank(Run("ingest", {}, root), config, "acme", tmp_path / "s.xlsx", None)

    assert loaded.lines[0].startswith("loaded as source file_id 1 (bank FY24-FY25,")
    assert rows_in(root, "acme", "SELECT txn_date, period FROM bank_lines ORDER BY txn_date") == [
        (date(2024, 3, 20), "FY24"),
        (date(2024, 4, 5), "FY25"),
    ]

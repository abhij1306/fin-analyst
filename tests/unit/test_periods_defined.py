"""Financial years as the company defines them (fin.periods): a fifteen-month first year, a change
of year end from December to March, and a bank statement across 31 March split by date."""

from collections import defaultdict
from datetime import date
from pathlib import Path

import duckdb
import pytest
from openpyxl import Workbook
from typer.testing import CliRunner

from fin.audit.errors import PeriodsNotDetected, SourcePeriodInvalid
from fin.audit.logger import Run
from fin.cli import app
from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.bank import ingest_bank
from fin.diligence.engagement import require_open
from fin.diligence.stub import parse_stub
from fin.extract.periods import column_period, define_year, months_in
from fin.forensic import bank as forensic_bank
from fin.metrics.missing import not_computed
from fin.paths import company_db_path
from fin.periods import Calendar, sync
from fin.reconcile.bank_lines import load
from fin.report.data import _scope_data
from fin.view.tabs import statements as view_statements
from tests.bank_fixtures import header_lines, table
from tests.engagement_root import engagement_folder
from tests.helpers import rows_in

runner = CliRunner()
APRIL = 4


def years(cal: Calendar, first: int, last: int) -> list[tuple[str, date, date, int, str | None]]:
    return [
        (y.label, y.start, y.end, y.months, y.prior)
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
    assert cal.part(date(2023, 6, 30), 6).label == "FY23-H1"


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
        assert "loaded" in out, out
        assert "failed 0" in out, out

    db = company_db_path(init_root, "acme")
    assert rows_in(
        init_root,
        "acme",
        "SELECT period_start, period_end, source FROM defined_years ORDER BY period_start",
    ) == [
        (date(2023, 1, 1), date(2024, 3, 31), "fy24.xlsx"),
        (date(2024, 4, 1), date(2025, 3, 31), "fy25.xlsx"),
    ]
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


def findings_of(root: Path) -> list[tuple[str, str, str, str]]:
    return rows_in(
        root,
        "acme",
        "SELECT file_name, check_name, status, other_file FROM findings "
        "WHERE check_name = 'period_conflict' ORDER BY finding_id",
    )


def test_a_year_that_overlaps_a_defined_one_is_held_with_a_finding(
    init_root: Path, tmp_path: Path
) -> None:
    ingest(str(statements(tmp_path / "fy24.xlsx", "Fifteen months ended 31.03.2024", 1500, None)))

    out = ingest(str(statements(tmp_path / "cy23.xlsx", "Year ended 31.12.2023", 1200, None)))

    assert "held" in out, out
    assert "failed 0" in out, out
    assert findings_of(init_root) == [("cy23.xlsx", "period_conflict", "open", "fy24.xlsx")]
    message = rows_in(init_root, "acme", "SELECT message FROM findings")[0][0]
    assert message.startswith(
        "it states a year from 2023-01-01 to 2023-12-31; fy24.xlsx defines one from 2023-01-01 "
        "to 2024-03-31"
    )
    assert rows_in(init_root, "acme", "SELECT DISTINCT period FROM current_facts") == [("FY24",)]


def test_accepting_an_overlap_that_leaves_figures_in_no_period_is_refused(
    init_root: Path, tmp_path: Path
) -> None:
    ingest(str(statements(tmp_path / "fy24.xlsx", "Fifteen months ended 31.03.2024", 1500, None)))
    ingest(str(statements(tmp_path / "cy23.xlsx", "Year ended 31.12.2023", 1200, None)))
    [(finding,)] = rows_in(init_root, "acme", "SELECT finding_id FROM findings")

    out = runner.invoke(app, ["findings", "accept", "acme", str(finding)]).output

    assert "E202" in out, out
    assert "fy24.xlsx (FY24)" in out, out
    assert "Nothing accepted" in out, out
    assert findings_of(init_root) == [("cy23.xlsx", "period_conflict", "open", "fy24.xlsx")]


def test_deleting_the_other_document_loads_the_held_one(init_root: Path, tmp_path: Path) -> None:
    ingest(str(statements(tmp_path / "fy24.xlsx", "Fifteen months ended 31.03.2024", 1500, None)))
    ingest(str(statements(tmp_path / "cy23.xlsx", "Year ended 31.12.2023", 1200, None)))
    [(doc_id,)] = rows_in(init_root, "acme", "SELECT doc_id FROM documents WHERE file_name = ?",
                          "fy24.xlsx")  # fmt: skip

    out = runner.invoke(app, ["document", "delete", "acme", str(doc_id)]).output

    assert "cy23.xlsx is loaded" in out, out
    assert rows_in(init_root, "acme", "SELECT period_start, period_end, source FROM defined_years"
                   ) == [(date(2023, 1, 1), date(2023, 12, 31), "cy23.xlsx")]  # fmt: skip
    assert findings_of(init_root) == [("cy23.xlsx", "period_conflict", "resolved", "fy24.xlsx")]


def test_a_quarter_loaded_before_the_year_that_makes_it_a_short_year_holds_that_year(
    init_root: Path, tmp_path: Path
) -> None:
    fy25 = statements(
        tmp_path / "fy25.xlsx",
        "Year ended 31.03.2025",
        1300,
        ("Three months ended 31.03.2024", 300),
    )
    cy23 = statements(tmp_path / "cy23.xlsx", "Year ended 31.12.2023", 1200, None)
    ingest(str(fy25))

    out = ingest(str(cy23))

    assert "held" in out, out
    assert "failed 0" in out, out
    assert findings_of(init_root) == [("cy23.xlsx", "period_conflict", "open", "fy25.xlsx")]
    assert (
        "would move periods that fy25.xlsx holds: FY24-Q4"
        in rows_in(init_root, "acme", "SELECT message FROM findings")[0][0]
    )
    [(finding,)] = rows_in(init_root, "acme", "SELECT finding_id FROM findings")

    accepted = runner.invoke(app, ["findings", "accept", "acme", str(finding)]).output

    assert "loaded" in accepted, accepted
    assert rows_in(
        init_root,
        "acme",
        "SELECT DISTINCT period, period_months, period_end FROM current_facts ORDER BY period_end",
    ) == [
        ("FY23", 12, date(2023, 12, 31)),
        ("FY24", 3, date(2024, 3, 31)),
        ("FY25", 12, date(2025, 3, 31)),
    ]
    with connect(company_db_path(init_root, "acme")) as con:
        shown = _scope_data(con, load_config(init_root).default_scope, defaultdict(str))
    assert shown["years"] == ["FY23", "FY24", "FY25"]
    assert shown["quarters"] == []


def bank_statement(tmp_path: Path, periods: str) -> tuple[Path, Path]:
    """A loaded statement from 15 March to 15 April 2024 with a receipt on each side of 31 March,
    in an engagement of `periods`."""
    root = engagement_folder(tmp_path)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE engagement SET periods = ?", [periods])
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
    return root, tmp_path / "s.xlsx"


def test_a_bank_statement_across_31_march_splits_by_date(tmp_path: Path) -> None:
    root, path = bank_statement(tmp_path, "FY24,FY25")

    loaded = ingest_bank(Run("ingest", {}, root), load_config(root), "acme", path, None)

    assert loaded.lines[0].startswith("loaded as source file_id 1 (bank FY24-FY25,")
    with connect(company_db_path(root, "acme")) as con:
        data = load(con, require_open(con, "acme"))
    assert sorted(data.receipt_period.values()) == ["FY24", "FY25"]
    assert list(data.periods) == ["FY24", "FY25"]


def test_a_receipt_outside_the_engagement_is_in_no_period(tmp_path: Path) -> None:
    root, path = bank_statement(tmp_path, "FY25")
    ingest_bank(Run("ingest", {}, root), load_config(root), "acme", path, None)

    with connect(company_db_path(root, "acme")) as con:
        data = load(con, require_open(con, "acme"))

    assert [r.day for r in data.receipts] == [date(2024, 4, 5)]
    assert list(data.receipt_period.values()) == ["FY25"]
    assert list(data.periods) == ["FY25"]


def test_a_change_from_march_to_december_after_march_years_renames_no_year(
    init_root: Path, tmp_path: Path
) -> None:
    march = statements(
        tmp_path / "fy24.xlsx", "Year ended 31.03.2024", 1200, ("Year ended 31.03.2023", 1100)
    )
    december = statements(
        tmp_path / "cy25.xlsx", "Year ended 31.12.2025", 1600, ("Nine months ended 31.12.2024", 900)
    )

    for path in (march, december):
        out = ingest(str(path))
        assert "loaded" in out, out
        assert "failed 0" in out, out

    assert rows_in(
        init_root,
        "acme",
        "SELECT DISTINCT period, period_months, period_end FROM current_facts ORDER BY period_end",
    ) == [
        ("FY23", 12, date(2023, 3, 31)),
        ("FY24", 12, date(2024, 3, 31)),
        ("FY24T", 9, date(2024, 12, 31)),
        ("FY25", 12, date(2025, 12, 31)),
    ]
    assert years(
        Calendar(
            APRIL,
            [
                (date(2022, 4, 1), date(2023, 3, 31)),
                (date(2023, 4, 1), date(2024, 3, 31)),
                (date(2025, 1, 1), date(2025, 12, 31)),
            ],
        ),
        2023,
        2025,
    )[1:] == [
        ("FY24", date(2023, 4, 1), date(2024, 3, 31), 12, "FY23"),
        ("FY24T", date(2024, 4, 1), date(2024, 12, 31), 9, None),
        ("FY25", date(2025, 1, 1), date(2025, 12, 31), 12, None),
    ]


def test_an_interim_column_before_the_year_it_belongs_to_is_named_from_that_year(
    init_root: Path, tmp_path: Path
) -> None:
    path = statements(
        tmp_path / "h1.xlsx", "Half year ended 31.12.2025", 700, ("Year ended 30.06.2025", 1300)
    )

    out = ingest(str(path))

    assert "loaded" in out, out
    assert "failed 0" in out, out
    assert rows_in(
        init_root,
        "acme",
        "SELECT DISTINCT period, period_months FROM current_facts ORDER BY period",
    ) == [("FY25", 12), ("FY26-H1", 6)]


def test_a_start_month_change_that_moves_loaded_periods_is_refused(init_root: Path) -> None:
    db = company_db_path(init_root, "acme")
    ensure_database(db, "company")
    with connect(db, write=True) as con:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'trial_balance', 'tb.xlsx', 's', 'a', 'FY25', "
            "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', 'loaded', 'r', now())"
        )
    config = init_root / "config.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(
        text.replace("fiscal_year_start_month = 4", "fiscal_year_start_month = 1"), "utf-8"
    )

    out = runner.invoke(app, ["status", "acme"]).output

    assert "E202" in out, out
    assert (
        "config.toml fiscal_year_start_month: it would move periods that loaded rows are in: "
        "tb.xlsx (FY25)" in " ".join(out.split())
    )


def test_a_year_that_moves_a_stored_register_line_is_refused(
    company: duckdb.DuckDBPyConnection,
) -> None:
    company.execute(
        "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
        "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES "
        "(1, 1, 'registers', 'sales.xlsx', 's', 'a', 'FY24-FY25', DATE '2024-01-01', "
        "DATE '2024-12-31', 'audited', 'p', 'loaded', 'r', now())"
    )
    company.execute(
        'INSERT INTO register_lines (file_id, sheet, "row", kind, invoice_no, invoice_date, '
        "amount_inr, period, run_id) VALUES (1, 'S', 2, 'sales', 'I1', DATE '2024-05-02', 10, "
        "'FY25', 'r')"
    )

    cal = Calendar(APRIL, [(date(2024, 1, 1), date(2024, 12, 31))])

    with pytest.raises(PeriodsNotDetected, match=r"loaded rows are in: sales.xlsx \(FY25\)"):
        sync(company, cal, "cy24.xlsx")


def test_a_superseded_source_file_does_not_hold_a_year_in_place(
    company: duckdb.DuckDBPyConnection,
) -> None:
    company.execute(
        "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
        "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES "
        "(1, 1, 'trial_balance', 'tb.xlsx', 's', 'a', 'FY25', DATE '2024-04-01', "
        "DATE '2025-03-31', 'audited', 'p', 'superseded', 'r', now())"
    )

    sync(company, Calendar(1, []), "config.toml fiscal_year_start_month")

    assert company.execute(
        "SELECT period_start FROM fiscal_periods WHERE period = 'FY25'"
    ).fetchall() == [(date(2025, 1, 1),)]


def test_an_engagement_opens_on_a_transition_year(init_root: Path, tmp_path: Path) -> None:
    ingest(str(statements(tmp_path / "fy24.xlsx", "Year ended 31.03.2024", 1200, None)))
    ingest(
        str(
            statements(
                tmp_path / "cy25.xlsx",
                "Year ended 31.12.2025",
                1600,
                ("Nine months ended 31.12.2024", 900),
            )
        )
    )

    out = runner.invoke(app, ["engagement", "open", "acme", "--periods", "FY25,FY24T,FY24"]).output

    assert rows_in(init_root, "acme", "SELECT periods FROM engagement") == [("FY24,FY24T,FY25",)], (
        out
    )


def test_a_stub_month_is_the_last_of_its_name_in_a_long_year() -> None:
    cal = Calendar(APRIL, [(date(2023, 1, 1), date(2024, 3, 31))])

    stub = parse_stub("FY24-YTD-FEB", ["FY22"], cal)

    assert (stub.start, stub.end) == (date(2023, 1, 1), date(2024, 2, 29))


def test_forensic_checks_a_statement_once_and_no_line_outside_the_engagement(
    tmp_path: Path,
) -> None:
    root, path = bank_statement(tmp_path, "FY25")
    ingest_bank(Run("ingest", {}, root), load_config(root), "acme", path, None)

    with connect(company_db_path(root, "acme")) as con:
        bank = forensic_bank.load(con, require_open(con, "acme"))

    assert [x.day for x in bank.lines("FY25")] == [date(2024, 4, 5)]
    assert [s.file_id for s in bank.checked_in("FY25")] == [1]


def test_a_statement_across_a_year_end_has_its_rows_checked_in_its_last_period(
    tmp_path: Path,
) -> None:
    root, path = bank_statement(tmp_path, "FY24,FY25")
    ingest_bank(Run("ingest", {}, root), load_config(root), "acme", path, None)

    with connect(company_db_path(root, "acme")) as con:
        bank = forensic_bank.load(con, require_open(con, "acme"))

    assert (bank.checked_in("FY24"), [s.file_id for s in bank.checked_in("FY25")]) == ([], [1])
    assert [x.day for x in bank.lines("FY24")] == [date(2024, 3, 20)]


def test_a_year_past_2099_is_a_coded_refusal() -> None:
    cal = Calendar(APRIL, [])
    span = (date(2099, 1, 1), date(2100, 3, 31))

    with pytest.raises(SourcePeriodInvalid, match="outside the years 2000 to 2099"):
        define_year(cal, span, "tb.xlsx", SourcePeriodInvalid)


def test_a_company_with_only_a_half_year_shows_it_on_the_statements_tab(
    init_root: Path, tmp_path: Path
) -> None:
    ingest(str(statements(tmp_path / "h1.xlsx", "Half year ended 30.09.2025", 700, None)))

    grids = view_statements(Run("view", {}, init_root), "acme")

    assert grids, grids
    assert grids[0]["heads"][1:] == ["FY26-H1"], grids


def test_zero_months_names_no_length_and_is_never_year_to_date() -> None:
    assert months_in("0 months ended 31.12.2024") is None
    cal = Calendar(APRIL, [])

    with pytest.raises(PeriodsNotDetected, match="does not say whether it is a quarter"):
        column_period(cal, "profit_and_loss", date(2024, 12, 31), None, where="p")


def test_a_balance_sheet_column_never_defines_a_year() -> None:
    cal = Calendar(APRIL, [])

    found = column_period(cal, "balance_sheet", date(2024, 12, 31), 15, where="p")

    assert (found.label, found.months) == ("FY25-9M", 9)
    assert (cal.defined, cal.added) == ([], [])

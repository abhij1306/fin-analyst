"""Validation gates (Phase 6) on the synthetic documents: each broken file is held with a finding
carrying its code (not rejected); every clean file passes every gate."""

from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner, Result

from fin.cli import app
from fin.db.conn import connect
from fin.paths import company_db_path
from tests.helpers import last_run_id

runner = CliRunner()


def ingest(company: str, path: Path) -> Result:
    return runner.invoke(app, ["ingest", company, str(path)])


def documents(root: Path, company: str) -> list[tuple[str, str]]:
    with connect(company_db_path(root, company)) as con:
        rows = con.execute("SELECT file_name, status FROM documents ORDER BY doc_id").fetchall()
    return [(name, status) for name, status in rows]


def findings(root: Path, company: str, check: str) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, company)) as con:
        return con.execute(
            "SELECT file_name, code, check_name, period, CAST(other_value AS VARCHAR), "
            "CAST(fin_value AS VARCHAR), status FROM findings WHERE check_name = ? "
            "ORDER BY finding_id LIMIT 1",
            [check],
        ).fetchall()


@pytest.mark.parametrize(
    ("company", "broken", "code", "check", "year", "expected", "actual"),
    [
        (
            "kestrel",
            "Kestrel_UNBALANCED_balance_sheet.xlsx",
            "E401",
            "balance_sheet",
            "FY25",
            "1286361000.00",
            "1291361000.00",
        ),
        (
            "kestrel",
            "Kestrel_SUBTOTAL_mismatch.xlsx",
            "E402",
            "subtotal",
            "FY24",
            "1034787000.00",
            "1036021000.00",
        ),
        (
            "tarang",
            "Tarang_FY2024-25_CASHFLOW_not_reconciling.pdf",
            "E403",
            "cash_flow",
            "FY25",
            "341619000.00",
            "342819000.00",
        ),
    ],
)
def test_broken_file_is_held_with_a_finding(
    init_root: Path,
    samples: Path,
    audit_query: Any,
    company: str,
    broken: str,
    code: str,
    check: str,
    year: str,
    expected: str,
    actual: str,
) -> None:
    result = ingest(company, samples / "broken" / broken)

    assert result.exit_code == 0, result.output
    assert f"{broken}: held as doc_id " in result.stdout
    assert "failed 0, pending review 0, held 1" in result.stderr
    assert documents(init_root, company) == [(broken, "held")]
    assert findings(init_root, company, check) == [
        (broken, code, check, year, expected, actual, "open")
    ]
    assert not (init_root / "review" / company / broken).exists()
    assert audit_query(
        "SELECT file_name, check_name, fiscal_year, CAST(expected AS VARCHAR), "
        "CAST(actual AS VARCHAR) FROM validation_results WHERE run_id = ? AND error_code = ? "
        "ORDER BY recorded_at LIMIT 1",
        [last_run_id(init_root), code],
    ) == [(broken, check, year, expected, actual)]
    assert audit_query(
        "SELECT file_name, code, status FROM findings WHERE run_id = ? AND code = ? "
        "ORDER BY recorded_at LIMIT 1",
        [last_run_id(init_root), code],
    ) == [(broken, code, "open")]


def test_comparatives_that_differ_are_a_finding_and_the_document_loads(
    init_root: Path, samples: Path, audit_query: Any
) -> None:
    first = "Bluepeak_Polymers_FY2023-24.xlsx"
    second = "Bluepeak_Polymers_FY2024-25_COMPARATIVE_mismatch.xlsx"
    assert ingest("bluepeak", samples / "clean" / "bluepeak" / first).exit_code == 0

    result = ingest("bluepeak", samples / "broken" / second)

    assert "failed 0, pending review 0, held 0" in result.stderr
    assert documents(init_root, "bluepeak") == [(first, "loaded"), (second, "loaded")]
    assert findings(init_root, "bluepeak", "cross_document") == [
        (second, "E404", "cross_document", "FY24", None, None, "open")
    ]
    assert audit_query(
        "SELECT CAST(expected AS VARCHAR), CAST(actual AS VARCHAR) FROM validation_results "
        "WHERE run_id = ? AND error_code = 'E404' AND message LIKE '%: other_expenses vs %'",
        [last_run_id(init_root)],
    ) == [("342100000.00", "377100000.00")]
    with connect(company_db_path(init_root, "bluepeak")) as con:
        differences = con.execute(
            "SELECT account, CAST(value AS VARCHAR), CAST(other_value AS VARCHAR) "
            "FROM document_differences ORDER BY account"
        ).fetchall()
    assert (
        differences.count(("other_expenses", "342100000.00", "377100000.00"))
        + differences.count(("other_expenses", "377100000.00", "342100000.00"))
        == 1
    )


def test_subtotal_finding_lists_the_lines_it_summed(init_root: Path, samples: Path) -> None:
    assert ingest("kestrel", samples / "broken" / "Kestrel_SUBTOTAL_mismatch.xlsx").exit_code == 0

    with connect(company_db_path(init_root, "kestrel")) as con:
        rows = con.execute(
            "SELECT other_source FROM findings WHERE label = 'total_expenses' AND period = 'FY24'"
        ).fetchall()

    assert rows == [
        (
            "sum of its lines: "
            "cost_of_materials +706,382,000.00 at Profit and Loss!D11; "
            "depreciation +39,358,000.00 at Profit and Loss!D14; "
            "employee_expense +107,753,000.00 at Profit and Loss!D12; "
            "finance_cost +25,650,000.00 at Profit and Loss!D13; "
            "other_expenses +155,644,000.00 at Profit and Loss!D15",
        )
    ]


def test_clean_fixtures_pass_every_gate(init_root: Path, samples: Path, audit_query: Any) -> None:
    for company in ("kestrel", "bluepeak", "tarang"):
        result = ingest(company, samples / "clean" / company)
        assert result.exit_code == 0, result.output

    assert audit_query(
        "SELECT company, check_name, count(*) FILTER (WHERE NOT passed), count(*) > 0 "
        "FROM validation_results GROUP BY ALL ORDER BY ALL"
    ) == [
        ("bluepeak", "balance_sheet", 0, True),
        ("bluepeak", "cross_document", 0, True),
        ("bluepeak", "pbt_tie", 0, True),
        ("bluepeak", "subtotal", 0, True),
        ("kestrel", "balance_sheet", 0, True),
        ("kestrel", "cash_flow", 0, True),
        ("kestrel", "pbt_tie", 0, True),
        ("kestrel", "subtotal", 0, True),
        ("tarang", "balance_sheet", 0, True),
        ("tarang", "cash_flow", 0, True),
        ("tarang", "cross_document", 0, True),
        ("tarang", "pbt_tie", 0, True),
        ("tarang", "subtotal", 0, True),
    ]
    assert audit_query(
        "SELECT file, level, message FROM events WHERE stage = 'validate' AND file LIKE 'kestrel/%'"
    ) == [
        (
            "kestrel/Kestrel_Forgings_Financials_FY23-FY25.xlsx",
            "warning",
            "cross_document and unit_sanity checks not run: no other loaded document has a "
            "confirmed figure for the same period, scope and account",
        )
    ]


def test_figures_off_by_a_unit_factor_are_a_unit_sanity_finding(
    init_root: Path, samples: Path, audit_query: Any
) -> None:
    clean = samples / "clean" / "bluepeak"
    assert ingest("bluepeak", clean / "Bluepeak_Polymers_FY2022-23.xlsx").exit_code == 0
    book = load_workbook(clean / "Bluepeak_Polymers_FY2023-24.xlsx")
    for sheet in book:
        assert sheet["C4"].value == "(Rs. in Crores)"
        sheet["C4"] = "(Rs. in Lakhs)"
    path = init_root / "Bluepeak_wrong_unit.xlsx"
    book.save(path)

    result = ingest("bluepeak", path)

    assert result.exit_code == 0, result.output
    assert documents(init_root, "bluepeak") == [
        ("Bluepeak_Polymers_FY2022-23.xlsx", "loaded"),
        (path.name, "held"),
    ]
    assert findings(init_root, "bluepeak", "unit_sanity")[0][1:3] == ("E405", "unit_sanity")
    assert audit_query(
        "SELECT DISTINCT check_name, passed FROM validation_results "
        "WHERE run_id = ? AND file_name = ? AND NOT passed",
        [last_run_id(init_root), path.name],
    ) == [("unit_sanity", False)]


def test_unmapped_line_skips_its_subtotal_check_and_says_so(
    init_root: Path, samples: Path, audit_query: Any
) -> None:
    book = load_workbook(samples / "clean" / "bluepeak" / "Bluepeak_Polymers_FY2024-25.xlsx")
    assert book["Standalone BS"]["A23"].value.strip() == "Sundry debtors"
    book["Standalone BS"]["A23"] = "Debtors outstanding over six months"
    path = init_root / "edited.xlsx"
    book.save(path)

    result = ingest("bluepeak", path)

    assert result.exit_code == 0, result.output
    assert audit_query(
        "SELECT level, message FROM events WHERE run_id = ? AND stage = 'validate' "
        "AND message LIKE 'subtotal%' ORDER BY seq",
        [last_run_id(init_root)],
    ) == [
        (
            "warning",
            f"subtotal check not run for {year} standalone: 1 balance_sheet line(s) have no "
            "confirmed account",
        )
        for year in ("FY24", "FY25")
    ]

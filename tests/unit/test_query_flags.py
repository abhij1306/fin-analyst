"""Raw source tables, their current views and what `fin sql` flags beside its rows."""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from fin.db.conn import connect
from fin.diligence.remove import SOURCE_FILE_TABLES
from fin.paths import company_db_path
from fin.query.flags import SOURCE_CURRENT
from tests.helpers import fin_output
from tests.tally_fixtures import write_trial_balance

RENT = "SELECT sum(closing_debit) AS rent FROM {} WHERE ledger = 'Rent'"

FACT = (
    "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, confirmed, "
    "run_id, period, period_months) VALUES (1, 1, 'revenue', $1, '2025-03-31', 'standalone', 100, "
    "true, 'r', $1, 12)"
)


@pytest.fixture
def root(init_root: Path, tmp_path: Path) -> Path:
    """acme with its FY25 trial balance sent twice: the second replaces the first."""
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    fin_output("ingest", "acme", str(write_trial_balance(tmp_path / "tb_v1.xlsx")))
    second = write_trial_balance(tmp_path / "tb_v2.xlsx", plant=True)
    assert "supersedes file_id 1" in fin_output("ingest", "acme", str(second))
    return init_root


def asked(sql: str) -> dict[str, Any]:
    shown = fin_output("sql", "acme", "--json", "--sql", sql)
    return json.loads(shown[: shown.rindex("}") + 1])


def test_a_replaced_file_counts_twice_in_the_raw_table_and_once_in_its_view(root: Path) -> None:
    raw = asked(RENT.format("trial_balance"))
    current = asked(RENT.format("trial_balance_current"))

    assert raw["rows"] == [{"rent": "240000.00"}]
    assert raw["flags"] == [
        "trial_balance also holds rows of files that were replaced or are held (tb_v1.xlsx), so a "
        "total counts them too: use trial_balance_current"
    ]
    assert current["rows"] == [{"rent": "120000.00"}]
    assert "flags" not in current


def test_a_query_that_looks_at_the_files_status_is_not_flagged(root: Path) -> None:
    sql = (
        "SELECT sum(closing_debit) AS rent FROM trial_balance JOIN source_files USING (file_id) "
        "WHERE ledger = 'Rent' AND status = 'loaded'"
    )
    assert asked(sql)["rows"] == [{"rent": "120000.00"}]
    assert "flags" not in asked(sql)


def test_every_raw_source_table_has_a_current_view_that_reads_loaded_files_only(root: Path) -> None:
    assert set(SOURCE_CURRENT) == set(SOURCE_FILE_TABLES) - {"payroll_units"}
    with connect(company_db_path(root, "acme")) as con:
        views = dict(con.execute("SELECT view_name, sql FROM duckdb_views()").fetchall())
    for view in SOURCE_CURRENT.values():
        assert re.search(r"current_files|status = \'loaded\'", views[view]), view


def test_a_join_to_the_files_without_a_status_filter_keeps_the_warning(root: Path) -> None:
    sql = RENT.format("trial_balance JOIN source_files USING (file_id)")

    [said] = asked(sql)["flags"]

    assert said.startswith("trial_balance also holds rows of files that were replaced")


def add_document(
    root: Path,
    status: str,
    periods: tuple[str, ...],
    findings: tuple[tuple[str, str | None], ...],
) -> None:
    """Document 1 (ar.pdf) with one revenue figure per period and findings (status, period)."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at, basis) VALUES ('ar.pdf', 'x', 1, 'FY25', "
            "'standalone', ?, 'a', 'r', now(), 'audited')",
            [status],
        )
        for period in periods:
            con.execute(FACT, [period])
        for state, period in findings:
            con.execute(
                "INSERT INTO findings (doc_id, code, check_name, finding, status, period, message, "
                "run_id, recorded_at, status_run_id, status_at) "
                "VALUES (1, 'E404', 'cross_document', ?, ?, ?, 'm', 'r', now(), 'r', now())",
                [f"{state} {period}", state, period],
            )


def test_accepted_findings_of_the_periods_asked_about_are_flagged(root: Path) -> None:
    add_document(root, "loaded", (), (("accepted", "FY25"),))

    [said] = asked("SELECT value FROM metrics WHERE period = 'FY25'")["flags"]

    assert said.startswith("doc_id 1 (ar.pdf) is used as filed: 1 accepted findings on FY25")
    assert "flags" not in asked("SELECT value FROM metrics WHERE period = 'FY24'")
    assert "flags" not in asked("SELECT 1 AS one")


def test_an_accepted_finding_with_no_period_is_on_every_period_of_its_document(root: Path) -> None:
    add_document(root, "loaded", ("FY24", "FY25"), (("accepted", None),))

    [said] = asked("SELECT value FROM current_facts WHERE period = 'FY25'")["flags"]

    assert said.startswith("doc_id 1 (ar.pdf) is used as filed: 1 accepted findings on FY25 (")
    assert "flags" not in asked("SELECT value FROM current_facts WHERE period = 'FY23'")


def test_a_held_document_is_never_said_to_be_used(root: Path) -> None:
    add_document(root, "held", ("FY25",), (("accepted", "FY25"), ("open", "FY25")))

    [said] = asked("SELECT value FROM current_facts WHERE period = 'FY25'")["flags"]

    assert "is held, so the current figures leave it out: it covers FY25; 1 open findings" in said


@pytest.mark.parametrize("view", ["metrics_wide", "period_figures"])
def test_a_view_that_reads_the_figures_warns_of_a_held_document(root: Path, view: str) -> None:
    add_document(root, "held", ("FY25",), (("open", "FY25"),))

    [said] = asked(f"SELECT count(*) AS n FROM {view}")["flags"]

    assert "is held, so the current figures leave it out" in said
    assert "flags" not in asked("SELECT count(*) AS n FROM documents")


def test_a_cut_list_of_periods_says_how_many_more(root: Path) -> None:
    add_document(root, "held", ("FY21", "FY22", "FY23", "FY24", "FY25"), (("open", None),))

    [said] = asked("SELECT count(*) AS n FROM current_facts")["flags"]

    assert "it covers FY21, FY22, FY23, FY24 and 1 more;" in said

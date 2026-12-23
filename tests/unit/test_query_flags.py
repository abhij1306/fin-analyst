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


@pytest.fixture
def root(init_root: Path, tmp_path: Path) -> Path:
    """acme with its FY25 trial balance sent twice: the second replaces the first."""
    fin_output("engagement", "open", "acme", "--periods", "FY25")
    fin_output("ingest", "acme", str(write_trial_balance(tmp_path / "tb_v1.xlsx")))
    second = write_trial_balance(tmp_path / "tb_v2.xlsx", plant=True)
    assert "supersedes file_id 1" in fin_output("ingest", "acme", str(second))
    return init_root


def asked(sql: str) -> dict[str, Any]:
    shown = fin_output("sql", "acme", "--sql", sql)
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


def test_accepted_findings_of_the_periods_asked_about_are_flagged(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at, basis) VALUES ('ar.pdf', 'x', 1, 'FY25', "
            "'standalone', 'loaded', 'a', 'r', now(), 'audited')"
        )
        con.execute(
            "INSERT INTO findings (doc_id, code, check_name, finding, status, period, message, "
            "run_id, recorded_at, status_run_id, status_at) "
            "VALUES (1, 'E404', 'cross_document', 'f', 'accepted', 'FY25', 'm', "
            "'r', now(), 'r', now())"
        )

    [said] = asked("SELECT value FROM metrics WHERE period = 'FY25'")["flags"]

    assert said.startswith("doc_id 1 (ar.pdf) is used as filed: 1 accepted findings on FY25")
    assert "flags" not in asked("SELECT value FROM metrics WHERE period = 'FY24'")
    assert "flags" not in asked("SELECT 1 AS one")

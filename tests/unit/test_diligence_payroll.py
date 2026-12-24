"""Payroll snapshot (fin.diligence.payroll): a synthetic Sparsh file loads with sheet!row lineage
and masked employee names and codes; amounts that look monthly are warned about; the unit is
the user's to confirm; gate G1 waits for it; what cannot load is refused with its code."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import (
    PayrollFileNotFound,
    SourcePeriodInvalid,
)
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import gates, payroll
from fin.diligence.sources import ingest_source
from fin.paths import audit_db_path, company_db_path
from tests.engagement_root import engagement_folder
from tests.helpers import fin, in_findings, rows
from tests.payroll_fixtures import EMPLOYEE_CODES, EMPLOYEE_NAMES, write_payroll


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with company acme and an open engagement for FY25, made once."""
    return engagement_folder(tmp_path_factory.mktemp("template"))


def load(root: Path, path: Path) -> list[str]:
    run = Run("ingest", {}, root)
    return ingest_source(run, load_config(root), "acme", path, "payroll", None).lines


def confirm(root: Path, ref: str, unit: str) -> list[str]:
    return payroll.confirm_unit(Run("payroll confirm-unit", {}, root), "acme", ref, unit)


def g1_payroll_lines(root: Path) -> list[dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        ctx = gates.context(con, root, "acme")
        g1 = gates.evaluate(ctx)[0]
    return [line for line in g1["checklist"] if "payroll" in line["text"]]


def test_payroll_loads_masked_with_lineage(root: Path, tmp_path: Path) -> None:
    lines = load(root, write_payroll(tmp_path / "payroll.xlsx"))

    assert lines[0] == "loaded as source file_id 1 (payroll FY25, profile sparsh_payroll)"
    assert lines[1] == (
        "payroll FY25: 4 employees as on 2025-03-31, 8 names newly masked "
        "(amounts are read as annual rupees)"
    )
    assert not any("WARNING" in line for line in lines)
    assert "unit not confirmed" in lines[-1]
    stored = rows(
        root,
        'SELECT sheet, "row", snapshot_date::VARCHAR, employee_name, employee_code, department, '
        "joining_date::VARCHAR, resign_date::VARCHAR, gross_salary, ctc FROM payroll_lines "
        'ORDER BY "row"',
    )
    assert [r[:2] for r in stored] == [("Employee Master", n) for n in (4, 5, 6, 7)]
    assert stored[0][2:8] == (
        "2025-03-31",
        "EMP-0001",
        "ECODE-0001",
        "Technology",
        "2019-04-01",
        None,
    )
    assert stored[2][7] == "2024-12-31"
    assert [int(r[8]) for r in stored] == [1200000, 1800000, 720000, 2400000]
    everything = repr(rows(root, "SELECT * FROM payroll_lines"))
    everything += repr(rows(root, "SELECT * FROM source_files"))
    for value in (*EMPLOYEE_NAMES, *EMPLOYEE_CODES):
        assert value not in everything
    masked = rows(root, "SELECT kind, count(*) FROM mask_values GROUP BY kind ORDER BY kind")
    assert masked == [("employee_code", 4), ("employee_name", 4)]


def test_amounts_that_look_monthly_are_warned_about(root: Path, tmp_path: Path) -> None:
    lines = load(root, write_payroll(tmp_path / "payroll.xlsx", monthly=True))

    warning = next(line for line in lines if line.startswith("WARNING"))
    assert warning == (
        "WARNING: the amounts look monthly (median gross Rs 125,000 and CTC Rs 142,500; "
        "under Rs 150,000: payroll_monthly_below = 150000 (fin's default))"
    )
    assert "fin payroll confirm-unit acme payroll.xlsx --annual|--monthly|--months <n>" in lines[-1]


def test_unit_is_confirmed_by_the_user_and_gate_g1_waits_for_it(root: Path, tmp_path: Path) -> None:
    assert g1_payroll_lines(root) == []
    load(root, write_payroll(tmp_path / "payroll.xlsx", monthly=True))

    [pending] = g1_payroll_lines(root)
    assert pending["ok"] is False
    assert pending["text"].startswith(
        "payroll payroll.xlsx (FY25): unit not confirmed (the amounts look monthly"
    )

    said_annual = confirm(root, "payroll.xlsx", "annual")
    [annual] = g1_payroll_lines(root)
    assert annual["ok"] is True
    assert annual["text"].startswith(
        "payroll payroll.xlsx (FY25): unit confirmed annual by the user"
    )
    assert said_annual[1].startswith("note: the amounts look monthly")

    said_monthly = confirm(root, "1", "monthly")
    [monthly] = g1_payroll_lines(root)
    assert monthly["ok"] is False
    assert "the user says the amounts are monthly" in monthly["text"]
    assert "does not convert" in said_monthly[1]
    assert rows(root, "SELECT file_id, unit FROM payroll_units") == [(1, "monthly")]


def test_confirm_unit_names_a_loaded_payroll_file(root: Path, tmp_path: Path) -> None:
    with pytest.raises(PayrollFileNotFound, match="Loaded payroll files: none"):
        confirm(root, "payroll.xlsx", "annual")
    load(root, write_payroll(tmp_path / "payroll.xlsx"))
    with pytest.raises(PayrollFileNotFound, match=r"file_id 1 payroll\.xlsx"):
        confirm(root, "other.xlsx", "annual")
    load(
        root,
        write_payroll(
            tmp_path / "later.xlsx", blank_code=False, bad_date=False, as_on="30-Mar-2025"
        ),
    )
    with pytest.raises(PayrollFileNotFound, match="a later snapshot superseded it"):
        confirm(root, "payroll.xlsx", "annual")
    assert rows(root, "SELECT file_id, status FROM source_files ORDER BY file_id") == [
        (1, "superseded"),
        (2, "loaded"),
    ]


def test_snapshot_outside_the_engagement_is_refused(root: Path, tmp_path: Path) -> None:
    with pytest.raises(SourcePeriodInvalid, match="snapshot date 2024-03-31 is in FY24"):
        load(root, write_payroll(tmp_path / "payroll.xlsx", as_on="31-Mar-2024"))
    assert rows(root, "SELECT count(*) FROM source_files") == [(0,)]


def test_an_unidentifiable_row_is_left_out_and_a_bad_date_stored_blank(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_payroll(tmp_path / "a.xlsx", blank_code=True))
    [(finding, message, printed)] = rows(root, "SELECT finding, message, fin_printed FROM findings")
    assert finding == "row_left_out"
    assert "no employee code" in message
    assert printed is None
    assert in_findings(root, (*EMPLOYEE_NAMES, *EMPLOYEE_CODES, "1800000")) == []
    assert rows(root, "SELECT status FROM source_files") == [("held",)]
    loaded = rows(root, "SELECT count(*) FROM payroll_lines")[0][0]

    load(root, write_payroll(tmp_path / "b.xlsx", bad_date=True))
    assert rows(root, "SELECT count(*) FROM payroll_lines WHERE file_id = 2") == [(loaded + 1,)]
    assert rows(root, "SELECT count(*) FROM payroll_lines WHERE joining_date IS NULL") == [(1,)]
    assert rows(
        root, "SELECT finding, fin_printed FROM findings WHERE file_id = 2 AND status = 'open'"
    ) == [("cell_not_read", None)]


def test_a_left_out_row_puts_no_name_or_salary_in_the_findings_or_the_audit_log(
    root: Path, tmp_path: Path
) -> None:
    ensure_database(audit_db_path(root), "audit")
    run = Run("ingest", {}, root)
    path = write_payroll(tmp_path / "a.xlsx", blank_code=True)
    ingest_source(run, load_config(root), "acme", path, "payroll", None)
    run.finish(0)

    with connect(audit_db_path(root)) as con:
        audited = con.execute("SELECT finding, fin_printed FROM findings").fetchall()
    assert audited == [("row_left_out", None)]
    assert in_findings(root, (*EMPLOYEE_NAMES, *EMPLOYEE_CODES, "1800000")) == []


def test_a_one_month_part_year_can_be_confirmed_as_its_total() -> None:
    stub = {"stub": "APR", "stub_start": date(2025, 4, 1), "stub_end": date(2025, 4, 30)}

    assert payroll.covers_stub(stub, "APR", 1)
    assert (
        "--months" not in fin("payroll", "confirm-unit", "acme", "p.xlsx", "--months", "1").output
    )

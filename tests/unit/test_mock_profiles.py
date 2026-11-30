"""The SPEC-23 row 1 files of the mock set (mock/extra/profiles/) load as mock/EXPECTED.md says:
E807 with the shipped profiles, then the draft beside them is proposed, confirmed and loaded."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from mock.generator import profiles_extra as px

runner = CliRunner()
EXTRA = Path(__file__).resolve().parents[2] / "mock" / "extra"


def fin(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return " ".join(result.output.split())


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    ensure_database(dictionary_db_path(root), "dictionary")
    ensure_database(company_db_path(root, "corvane"), "company")
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def one(root: Path, sql: str) -> tuple:
    with connect(company_db_path(root, "corvane")) as con:
        found = con.execute(sql).fetchone()
    assert found is not None
    return found


def test_the_staff_list_loads_with_its_draft(root: Path) -> None:
    export = str(EXTRA / px.PAYROLL_FILE)
    assert "fin profile propose" in fin("ingest", "corvane", export, "--kind", "payroll", code=2)
    draft = str(EXTRA / "profiles" / "corvane_staff_list.toml")
    shown = fin("profile", "propose", "corvane", export, "--kind", "payroll", "--from", draft)
    assert "unit: 1 rupees per unit, from profile corvane_staff_list" in shown
    assert one(root, "SELECT count(*) FROM source_files") == (0,)
    fin("profile", "confirm", "corvane_staff_list")
    fin("ingest", "corvane", export, "--kind", "payroll")
    assert one(root, "SELECT count(*), count(department) FROM payroll_lines") == (9, 0)


def test_the_lakhs_trial_balance_reads_its_unit_line(root: Path, tmp_path: Path) -> None:
    export = str(EXTRA / px.TB_FILE)
    assert "E807" in fin("ingest", "corvane", export, "--kind", "trial_balance", code=2)
    draft = str(EXTRA / "profiles" / "corvane_tb_lakhs.toml")
    pinned = tmp_path / "corvane_tb_rupees.toml"
    pinned.write_text(px.TB_DRAFT.replace("[columns]", "unit = 1\n\n[columns]"), encoding="utf-8")
    refused = fin("profile", "propose", "corvane", export, "--kind", "trial_balance", "--from",
                  str(pinned), code=2)  # fmt: skip
    assert "E109" in refused
    shown = fin("profile", "propose", "corvane", export, "--kind", "trial_balance", "--from", draft)
    assert "unit: 100000 rupees per unit, from the file's unit line '(Rs. in Lakhs)'" in shown
    fin("profile", "confirm", "corvane_tb_lakhs")
    fin("ingest", "corvane", export, "--kind", "trial_balance")
    found = one(
        root,
        "SELECT sum(closing_debit), sum(closing_credit) FROM trial_balance "
        "WHERE row_type = 'ledger'",
    )
    assert found == (50_918_000, 50_918_000)
    assert one(root, "SELECT unit_from FROM source_files") == (
        "the file's unit line '(Rs. in Lakhs)'",
    )

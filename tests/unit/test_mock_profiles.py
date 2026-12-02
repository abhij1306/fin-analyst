"""The SPEC-23 row 1 files of the mock set (mock/extra/profiles/) load as mock/EXPECTED.md says:
E807 with the shipped profiles, then the draft beside them is proposed, confirmed and loaded."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from mock.generator import profiles_extra as px
from tests.engagement_root import open_engagement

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
    open_engagement(root, "corvane", "FY24,FY25")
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
    unprofiled = " ".join(fin("ingest", "corvane", export, "--kind", "trial_balance").split())
    assert "loaded as table load 1" in unprofiled
    assert "no trial_balance column profile matches its headers" in unprofiled
    assert one(root, "SELECT status FROM findings WHERE check_name = 'no_profile'") == ("open",)
    draft = str(EXTRA / "profiles" / "corvane_tb_lakhs.toml")
    pinned = tmp_path / "corvane_tb_rupees.toml"
    pinned.write_text(px.TB_DRAFT.replace("[columns]", "unit = 1\n\n[columns]"), encoding="utf-8")
    pinned_preview = fin("profile", "propose", "corvane", export, "--kind", "trial_balance",
                         "--from", str(pinned))  # fmt: skip
    assert "not_read: unit_differs" in pinned_preview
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
    assert one(root, "SELECT status FROM findings WHERE check_name = 'no_profile'") == ("resolved",)

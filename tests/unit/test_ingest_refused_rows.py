"""A document whose rows the database refuses (E891) fails that file only: it goes to review/
with the code, nothing of it is stored, and the next file of the batch loads (docs/errors.md)."""

import json
import shutil
from pathlib import Path

import duckdb
import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

import fin.ingest
from fin.cli import app
from fin.db.conn import connect
from fin.paths import company_db_path

runner = CliRunner()
KESTREL = (
    Path(__file__).parent.parent
    / "fixtures/sample-financials/clean/kestrel/Kestrel_Forgings_Financials_FY23-FY25.xlsx"
)


def test_rows_the_database_refuses_fail_their_file_and_the_next_file_loads(
    data_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    inbox = tmp_path / "in"
    inbox.mkdir()
    shutil.copy(KESTREL, inbox / "a_refused.xlsx")
    book = load_workbook(KESTREL)
    book.save(inbox / "b_good.xlsx")
    real = fin.ingest.copy_review_accounts
    calls: list[int] = []

    def refuse_first(root: Path, con: duckdb.DuckDBPyConnection) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise duckdb.ConstraintException("Constraint Error: a value the column cannot store")
        real(root, con)

    monkeypatch.setattr(fin.ingest, "copy_review_accounts", refuse_first)

    result = runner.invoke(app, ["ingest", "kestrel", str(inbox)])

    assert result.exit_code == 1, result.output
    reason = json.loads((data_root / "review/kestrel/a_refused.xlsx.error.json").read_text("utf-8"))
    assert reason["code"] == "E891"
    assert "a_refused.xlsx: the database refused its rows" in reason["message"]
    with connect(company_db_path(data_root, "kestrel")) as con:
        assert con.execute("SELECT file_name FROM documents").fetchall() == [("b_good.xlsx",)]

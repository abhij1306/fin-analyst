"""A bank account number inside a ledger or file name never reaches the chat or the deal page (the
client's answer 1); the books keep the ledger as filed, and Claude can name it by what it sees."""

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect
from fin.paths import company_db_path
from fin.view.sync import sync
from tests import tally_fixtures
from tests.bank_fixtures import write_statement
from tests.engagement_root import engagement_root

runner = CliRunner()
NUMBER = "987600123456"
LEDGER = f"ICICI Bank A/c {NUMBER}"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = engagement_root(tmp_path)
    (root / "logs").mkdir()
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    rows = [
        (level, LEDGER if name == tally_fixtures.BANK else name, *rest)
        for level, name, *rest in tally_fixtures.TRIAL_BALANCE
    ]
    monkeypatch.setattr(tally_fixtures, "TRIAL_BALANCE", rows)
    book = tally_fixtures.write_trial_balance(tmp_path / "tb.xlsx")
    said("ingest", "acme", str(book), "--kind", "trial_balance")
    return root


def said(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output


def stored(root: Path, sql: str) -> list[tuple[object, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def test_a_bank_ledger_is_printed_with_a_token_and_stored_as_filed(root: Path) -> None:
    for shown in (
        said("map", "ledgers", "acme"),
        said("map", "ledgers", "acme", "--json"),
        said("sql", "acme", "--sql", "SELECT ledger, closing_debit FROM trial_balance"),
    ):
        assert "ICICI Bank A/c ACCT-0001" in shown
        assert NUMBER not in shown
    assert stored(root, "SELECT ledger FROM ledger_accounts WHERE ledger LIKE 'ICICI%'") == [
        (LEDGER,)
    ]


def test_a_proposal_names_the_ledger_as_it_was_shown(root: Path, tmp_path: Path) -> None:
    file = tmp_path / "ledgers.json"
    shown = "ICICI Bank A/c ACCT-0001"
    row = {"ledger": shown, "account": "cash", "confidence": 0.9, "reason": "bank"}
    file.write_text(json.dumps([row]), encoding="utf-8")

    said("map", "ledgers", "acme", str(file))

    [(ledger, account)] = stored(
        root, "SELECT ledger, account FROM ledger_accounts WHERE status = 'proposed'"
    )
    assert (ledger, account) == (LEDGER, "cash")
    again = said("map", "ledgers", "acme", str(file.with_name("missing.json")), code=2)
    assert NUMBER not in again


def test_an_error_masks_the_number_too(root: Path, tmp_path: Path) -> None:
    file = tmp_path / "ledgers.json"
    row = {"ledger": LEDGER, "account": "no_such_account", "confidence": 1, "reason": LEDGER}
    file.write_text(json.dumps([row | {"ledger": f"{LEDGER} x"}]), encoding="utf-8")

    shown = said("map", "ledgers", "acme", str(file), code=2)

    assert "E304" in shown
    assert NUMBER not in shown


def test_the_deal_page_holds_the_token_before_any_statement_is_loaded(root: Path) -> None:
    sync(root, "acme")

    files = list((root / "views" / "acme").iterdir())
    text = "".join(f.read_text(encoding="utf-8") for f in files)
    assert "ICICI Bank A/c ACCT-0001" in text
    assert NUMBER not in text


def test_a_bank_file_name_is_masked_in_the_data_room_plan(root: Path, tmp_path: Path) -> None:
    room = tmp_path / "room"
    room.mkdir()
    write_statement(room / "icici_55667788990011_fy25.xlsx")

    said("dataroom", "scan", "acme", str(room))
    shown = said("dataroom", "plan", "acme")

    assert "icici_ACCT-0002_fy25.xlsx" in shown
    assert "55667788990011" not in shown


def test_the_exported_request_list_masks_a_file_name(root: Path, tmp_path: Path) -> None:
    file = write_statement(tmp_path / "icici_55667788990011_fy25.xlsx")
    said("ingest", "acme", str(file), "--kind", "bank")

    said("requests", "export", "acme")

    [path] = (root / "exports" / "acme").glob("*/requests.xlsx")
    sheet = load_workbook(path).worksheets[0]
    files = [str(row[-1]) for row in sheet.iter_rows(values_only=True)]
    assert "icici_ACCT-0002_fy25.xlsx" in files


def test_an_amount_of_nine_digits_is_printed_as_it_is(root: Path) -> None:
    shown = said("sql", "acme", "--sql", "SELECT 123456789012 AS amount")

    assert '"amount": 123456789012' in shown

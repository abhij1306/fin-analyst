"""Data-pack hygiene checks (fin.diligence.hygiene, SPEC-22 item 8): a swapped day and month, books
cut short of the period end, and an unbalanced trial balance are findings, never repairs; a day
above 12 is never flagged."""

import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect
from fin.diligence import hygiene
from fin.diligence.registers import Line
from fin.diligence.sources import ingest_source
from fin.diligence.tally import Entry, TbRow
from fin.paths import company_db_path
from fin.periods import Calendar
from tests.engagement_root import engagement_folder
from tests.recon_fixtures import write_trial_balance
from tests.tally_fixtures import CUSTOMERS, write_ledger_vouchers
from tests.tally_fixtures import write_trial_balance as write_balanced_tb

ENGAGEMENT = {
    "periods": "FY24,FY25",
    "stub": "FY26-YTD-SEP",
    "stub_start": date(2025, 4, 1),
    "stub_end": date(2025, 9, 30),
}
D = Decimal


def line(day: date, row: int = 2) -> Line:
    return Line("sales", "Sales", row, day, D("120000.00"), {"invoice_no": f"INV-{row}"})


def test_a_date_outside_the_engagement_that_swaps_into_it_is_a_finding() -> None:
    found = hygiene.date_swaps([line(date(2025, 11, 5))], "reg.xlsx", ENGAGEMENT, Calendar(4, []))

    assert len(found) == 1
    f = found[0]
    assert (f["check_name"], f["period"], f["label"]) == ("register_date_swap", "FY26-YTD-SEP",
                                                          "INV-2 (Sales!2)")  # fmt: skip
    assert (f["fin_printed"], f["other_printed"]) == ("2025-11-05", "2025-05-11")
    assert f["fin_value"] == D("120000.00")


@pytest.mark.parametrize(
    "day",
    [
        date(2025, 11, 13),
        date(2025, 11, 11),
        date(2024, 11, 5),
        date(2027, 11, 5),
    ],
    ids=["day-above-12", "day-equals-month", "inside-the-engagement", "swapped-still-outside"],
)
def test_other_dates_are_never_flagged(day: date) -> None:
    assert hygiene.date_swaps([line(day)], "reg.xlsx", ENGAGEMENT, Calendar(4, [])) == []


def test_a_bill_dated_the_first_of_a_month_billed_later_is_not_a_swap() -> None:
    """The 1st of November is a day the company bills on when November, or the month before it, has
    an invoice after the 12th."""
    first, cal = line(date(2025, 11, 1)), Calendar(4, [])
    for billed in (date(2025, 11, 20), date(2025, 10, 31)):
        assert hygiene.date_swaps([first, line(billed, 3)], "reg.xlsx", ENGAGEMENT, cal) == []
    assert len(hygiene.date_swaps([first], "reg.xlsx", ENGAGEMENT, cal)) == 1


def entry(day: date) -> Entry:
    return Entry("LV", 5, "Rent", day, "Bank", "Payment", "1", D(1), D(0))


FILE = {"file_name": "lv.xlsx", "period": "FY25", "period_end": date(2025, 3, 31)}


def test_books_cut_short_name_the_period_s_trial_balance() -> None:
    found = hygiene.cut_short([entry(date(2025, 1, 31))], FILE, "tb.xlsx", (31, "fin's default"))

    assert len(found) == 1
    f = found[0]
    assert (f["check_name"], f["other_file"]) == ("books_cut_short", "tb.xlsx")
    assert (f["fin_printed"], f["other_printed"]) == ("2025-01-31", "2025-03-31")
    assert "59 days before" in f["message"]
    assert "books_end_days 31, fin's default" in f["message"]


def test_books_within_the_rule_or_with_no_voucher() -> None:
    assert hygiene.cut_short([entry(date(2025, 3, 1))], FILE, "tb.xlsx", (31, "x")) == []
    assert hygiene.cut_short([entry(date(2025, 3, 1))], FILE, "tb.xlsx", (20, "x")) != []
    empty = hygiene.cut_short([], FILE, None, (31, "x"))
    assert empty[0]["fin_printed"] == "no voucher"
    assert empty[0]["other_file"] is None


def tb(con: duckdb.DuckDBPyConnection, rows: list[TbRow]) -> list[dict[str, Any]]:
    names = [r.name for r in rows]
    return hygiene.unbalanced(con, rows, names, {"file_name": "tb.xlsx", "period": "FY25"})


@pytest.fixture
def mappings() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE TABLE ledger_accounts (ledger VARCHAR, status VARCHAR, statement VARCHAR)")
    return con


def test_a_balanced_trial_balance_with_profit_and_loss_ledgers_is_quiet(
    mappings: duckdb.DuckDBPyConnection,
) -> None:
    rows = [
        TbRow("TB", 6, "group", "Indirect Expenses", None, D(100), D(0)),
        TbRow("TB", 7, "ledger", "Rent", 0, D(100), D(0)),
        TbRow("TB", 8, "ledger", "Bank", None, D(0), D(100)),
    ]
    assert tb(mappings, rows) == []


def test_debits_not_netting_to_credits_and_no_profit_and_loss_ledger(
    mappings: duckdb.DuckDBPyConnection,
) -> None:
    rows = [
        TbRow("TB", 6, "group", "Current Assets", None, D(150), D(0)),
        TbRow("TB", 7, "ledger", "Bank", 0, D(150), D(0)),
        TbRow("TB", 8, "ledger", "Share Capital", None, D(0), D(100)),
    ]
    found = tb(mappings, rows)

    assert [f["finding"] for f in found] == ["debits_credits_differ", "no_profit_and_loss_ledgers"]
    assert (found[0]["fin_value"], found[0]["other_value"], found[0]["difference"]) == (
        D(150), D(100), D(50))  # fmt: skip
    mappings.execute("INSERT INTO ledger_accounts VALUES ('Bank', 'confirmed', 'profit_and_loss')")
    assert [f["finding"] for f in tb(mappings, rows)] == ["debits_credits_differ"]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_folder(tmp_path_factory.mktemp("hygiene"))


def load(root: Path, path: Path, kind: str) -> list[str]:
    return ingest_source(Run("ingest", {}, root), load_config(root), "acme", path, kind, None).lines


def findings(root: Path) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(
            "SELECT check_name, finding, other_file, status FROM findings ORDER BY finding_id"
        ).fetchall()


def test_loads_record_the_findings_and_keep_the_rows(template: Path, tmp_path: Path) -> None:
    root = Path(shutil.copytree(template, tmp_path / "data"))
    unbalanced = {"Current Assets": [("Bank", 150, 0)], "Capital": [("Share Capital", 0, 100)]}
    tb_path = write_trial_balance(tmp_path / "tb.xlsx", unbalanced, "1-Apr-2024 to 31-Mar-2025")
    lines = load(root, tb_path, "trial_balance")
    assert any("do not net to zero" in x for x in lines)
    assert findings(root) == [
        ("tb_unbalanced", "debits_credits_differ", None, "open"),
        ("tb_unbalanced", "no_profit_and_loss_ledgers", None, "open"),
    ]

    load(root, write_balanced_tb(tmp_path / "tb2.xlsx"), "trial_balance")
    lines = load(
        root, write_ledger_vouchers(tmp_path / "lv.xlsx", [CUSTOMERS[0]]), "ledger_vouchers"
    )

    assert lines[-1].startswith("finding: Ledger Vouchers FY25: last voucher 2024-05-30")
    assert findings(root)[-1] == ("books_cut_short", "last_voucher_early", "tb2.xlsx", "open")
    assert [f[3] for f in findings(root)[:2]] == ["superseded", "superseded"]
    with connect(company_db_path(root, "acme")) as con:
        assert con.execute("SELECT count(*) FROM ledger_entries").fetchone() == (2,)

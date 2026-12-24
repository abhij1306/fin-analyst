"""Normalised working capital (db/schema/diligence_nwc.sql) on the synthetic engagement of
tests/qoe_fixtures.py: year-end and stub figures from the trial balances, monthly figures from the
Ledger Vouchers on the previous trial balance's closing, only for ledgers that tie."""

import csv
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fin.config import Display
from fin.db import schema
from fin.db.conn import connect
from fin.paths import company_db_path
from fin.report.document import substitute
from tests.helpers import rows
from tests.qoe_fixtures import build_root
from tests.tally_fixtures import CUSTOMERS, VENDORS

D = Decimal
UNIT = Display("rupees", 2, "minus", "Rs")


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_root(tmp_path_factory.mktemp("qoe"))


def test_year_end_working_capital_is_the_trial_balance_rolled_up_by_component(root: Path) -> None:
    got = rows(
        root,
        "SELECT period, basis, trade_receivables, trade_payables, net_working_capital, "
        "unmapped_ledgers FROM nwc_year_end ORDER BY period_end",
    )
    assert got == [
        ("FY24", "unaudited", D("150000"), D("70000"), D("80000"), 0),
        ("FY25", "unaudited", D("764000"), D("200000"), D("564000"), 0),
        ("FY26-H1", "unaudited", D("900000"), D("250000"), None, 0),
    ]


def test_every_year_end_figure_has_its_trial_balance_rows(root: Path) -> None:
    got = rows(
        root,
        'SELECT period, ledger, balance, sheet, "row" FROM nwc_year_end_lines '
        "WHERE period = 'FY24' ORDER BY ledger",
    )
    assert sorted((p, ledger, b) for p, ledger, b, _, _ in got) == sorted(
        [
            ("FY24", CUSTOMERS[0], D("100000")),
            ("FY24", CUSTOMERS[1], D("50000")),
            ("FY24", VENDORS[0], D("50000")),
            ("FY24", VENDORS[1], D("20000")),
        ]
    )
    assert all(sheet == "Trial Balance" and row > 0 for _, _, _, sheet, row in got)


def test_monthly_working_capital_starts_from_the_previous_year_end(root: Path) -> None:
    got = rows(
        root,
        "SELECT month_end::VARCHAR, net_working_capital, ledgers_included, ledgers_excluded "
        "FROM nwc_monthly WHERE period = 'FY25' ORDER BY month_end",
    )
    assert [(m, n) for m, n, _, _ in got[:3]] == [
        ("2024-04-30", D("80000")),
        ("2024-05-31", D("694000")),
        ("2024-06-30", D("564000")),
    ]
    assert len(got) == 12
    assert got[-1][0] == "2025-03-31"
    assert {(i, x) for _, _, i, x in got} == {(4, 0)}
    assert got[-1][1] == D("564000")


def test_a_ledger_that_does_not_tie_is_left_out_with_its_reason(root: Path) -> None:
    got = rows(
        root,
        "SELECT ledger, status, reason FROM nwc_monthly_ledgers WHERE period = 'FY26-H1' "
        "ORDER BY ledger",
    )
    assert (CUSTOMERS[1], "excluded", "movements do not tie to the trial balance") in got
    month = rows(
        root,
        "SELECT month_end::VARCHAR, ledgers_included, ledgers_excluded FROM nwc_monthly "
        "WHERE period = 'FY26-H1' ORDER BY month_end",
    )
    assert month
    assert month[-1][0] == "2025-09-30"
    assert month[-1][2] > 0


def test_stock_nil_at_the_year_end_is_missing_in_a_month_when_its_ledger_does_not_tie(
    root: Path, tmp_path: Path
) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    monthly = "SELECT DISTINCT missing_components FROM nwc_monthly WHERE period = 'FY25'"
    assert rows(copy, monthly) == [(None,)]
    with connect(company_db_path(copy, "acme"), write=True) as con:
        con.execute(
            "UPDATE ledger_accounts SET account = 'inventories' WHERE ledger = ?", [VENDORS[0]]
        )
        con.execute("UPDATE recon_items SET kind = 'difference' WHERE key = ?", [VENDORS[0]])
    assert rows(copy, monthly) == [("inventories",)]


def test_a_provision_under_an_account_reduces_its_component_too(root: Path, tmp_path: Path) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    with connect(company_db_path(copy, "acme"), write=True) as con:
        con.execute("INSERT INTO review_accounts VALUES ('bad_debts', 'trade_receivables', -1)")
        con.execute(
            "UPDATE ledger_accounts SET account = 'bad_debts', side = -side WHERE ledger = ?",
            [CUSTOMERS[1]],
        )
    figures = "SELECT trade_receivables, net_working_capital FROM "
    [year] = rows(copy, figures + "nwc_year_end WHERE period = 'FY24'")
    [month] = rows(copy, figures + "nwc_monthly WHERE month_end = '2024-04-30'")
    assert year == month == (D("150000"), D("80000"))


def test_a_reconciliation_that_ran_on_other_files_is_not_used(root: Path, tmp_path: Path) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    with connect(company_db_path(copy, "acme"), write=True) as con:
        con.execute("UPDATE recon_runs SET right_file_id = 999 WHERE period = 'FY25'")
    assert rows(copy, "SELECT count(*) FROM nwc_monthly WHERE period = 'FY25'") == [(0,)]
    assert rows(copy, "SELECT DISTINCT reason FROM nwc_monthly_ledgers WHERE period = 'FY25'") == [
        ("gl_vs_tb has not run on the current files",)
    ]


def test_the_first_year_has_no_monthly_view_without_the_previous_trial_balance(
    root: Path,
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE source_files SET status = 'superseded' "
            "WHERE period = 'FY24' AND kind = 'trial_balance'"
        )
    got = rows(root, "SELECT count(*) FROM nwc_monthly WHERE period = 'FY25'")
    assert got == [(0,)]
    reasons = rows(
        root,
        "SELECT DISTINCT reason FROM nwc_monthly_ledgers WHERE period = 'FY25'",
    )
    assert reasons == [("no previous trial balance",)]


def test_a_net_working_capital_reference_carries_its_missing_components() -> None:
    """DI-6: the narrative says why there is no net, as the table does."""
    data = {
        "periods_shown": ["FY25"],
        "figures": {"net_working_capital": {"FY25": None}},
        "figure_notes": {"net_working_capital": {"FY25": "no ledger for inventories"}},
    }
    shown = {"statements": None, "engagement": data}

    text, _ = substitute("NWC {{figure:net_working_capital:FY25}}.", shown, UNIT)

    assert text == "NWC n/a (no ledger for inventories)."


def test_a_ledger_in_net_debt_is_left_out_of_working_capital_and_named(
    root: Path, tmp_path: Path
) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    year_end = (
        "SELECT trade_payables, net_working_capital, missing_components, in_net_debt "
        "FROM nwc_year_end WHERE period = 'FY25'"
    )
    [before] = rows(copy, year_end)
    assert (before[0], before[1], before[3]) == (D("200000"), D("564000"), None)
    with connect(company_db_path(copy, "acme"), write=True) as con:
        for ledger in VENDORS[:2]:
            con.execute(
                "INSERT INTO netdebt_classes (ledger, debt_class, status, reason, run_id, "
                "changed_at) VALUES (?, 'debt_like', 'confirmed', 'overdue', 'r', now())",
                [ledger],
            )

    [(payables, net, missing, named)] = rows(copy, year_end)
    assert (payables, net) == (D("0"), D("764000"))
    assert missing is None
    assert named == ", ".join(sorted(f"{v} (debt_like)" for v in VENDORS[:2]))
    assert rows(
        copy,
        "SELECT DISTINCT status, reason FROM nwc_monthly_ledgers WHERE account = 'trade_payables'",
    ) == [("excluded", "counted in net debt (debt_like)")]


def test_a_balance_sheet_with_unmapped_lines_does_not_say_a_component_is_absent(
    root: Path, tmp_path: Path
) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    with connect(company_db_path(copy, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (900, 2, 'BS', 'C90', "
            "'balance_sheet', '', 'Goods lying with agents', '', '', 1, 'r0')"
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, fiscal_year, period_end, scope, value, confirmed, "
            "run_id, period, period_months) VALUES (900, 2, 'FY25', '2025-03-31', 'standalone', "
            "50000, false, 'r0', 'FY25', 12)"
        )

    [(net, missing)] = rows(
        copy,
        "SELECT net_working_capital, missing_components FROM nwc_year_end WHERE period = 'FY25'",
    )
    assert net is None
    assert "inventories" in missing


def test_stock_printed_by_its_kinds_only_is_not_absent(root: Path, tmp_path: Path) -> None:
    copy = Path(shutil.copytree(root, tmp_path / "data"))
    absent = "SELECT list_contains(components, 'inventories') FROM nwc_absent WHERE period = 'FY25'"
    assert rows(copy, absent) == [(True,)]
    with connect(company_db_path(copy, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (900, 2, 'BS', 'C90', "
            "'balance_sheet', '', 'Raw materials', '', '', 1, 'r0')"
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (900, 2, 'raw_materials', 'FY25', "
            "'2025-03-31', 'standalone', 50000, true, 'r0', 'FY25', 12)"
        )
    assert rows(copy, absent) == [(False,)]


def test_the_kinds_of_stock_are_the_dictionarys() -> None:
    folder = Path(__file__).parents[2] / "templates" / "dictionary"
    with (folder / "schedule_iii.csv").open(encoding="utf-8") as handle:
        kinds = [r["account"] for r in csv.DictReader(handle) if r["parent"] == "inventories"]
    view = (Path(schema.__file__).parent / "schema" / "diligence_nwc.sql").read_text(
        encoding="utf-8"
    )
    assert kinds == re.findall(r"'(\w+)'", view.split("unnest([")[1].split("]")[0])

"""Amounts round half up like every other figure, the service-day split is rounded once, and a
review account stands in for a total line it sits under (the signed sum of every child)."""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pytest

from fin.db.schema import in_memory
from fin.diligence import bank as diligence_bank
from fin.diligence import payroll
from fin.extract import ledger
from fin.map import dictionary
from fin.map.dictionary import Account
from fin.reconcile import cutoff
from fin.reconcile.timing import spread

UNIT = SimpleNamespace(unit=1)


@pytest.fixture
def company() -> Iterator[duckdb.DuckDBPyConnection]:
    with in_memory("company") as con:
        yield con


def test_ledger_payroll_and_bank_amounts_round_half_up() -> None:
    assert ledger.amount("0.125", UNIT, "x") == Decimal("0.13")  # type: ignore[arg-type]
    assert payroll.money("2.345", UNIT, "x") == Decimal("2.35")  # type: ignore[arg-type]
    assert diligence_bank._money("1,000.125") == Decimal("1000.13")


def test_the_service_day_split_is_rounded_once_the_same_way(
    company: duckdb.DuckDBPyConnection,
) -> None:
    assert spread(Decimal("100.01"), date(2025, 3, 31), date(2025, 4, 1)) == {
        "2025-03": Decimal("50.01"),
        "2025-04": Decimal("50.00"),
    }
    company.execute(
        "INSERT INTO source_files VALUES (1, 1, 'registers', 'reg.xlsx', 'x', 'a', 'FY25', "
        "'2024-04-01', '2025-03-31', 'audited', 'p', 'loaded', NULL, 'r', now(), NULL, NULL)"
    )
    company.execute(
        'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
        "invoice_date, service_start, service_end, amount_inr, run_id) VALUES (1, 'Sales', 2, "
        "'sales', 'CUST-0001', 'S-1', '2025-03-30', '2025-03-31', '2025-04-01', 100.01, 'r')"
    )

    [row] = cutoff._rows(
        company, 1, "sales", date(2025, 3, 31), date(2025, 3, 1), date(2025, 4, 30)
    )

    assert row[10] == Decimal("50.01")
    assert company.execute("SELECT day_share(-100.01, 1, 2)").fetchone() == (Decimal("-50.01"),)


def test_a_stand_in_total_is_the_signed_sum_of_every_child_with_review_accounts(
    company: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    accounts = {
        "tax_expense": Account("profit_and_loss", "total_tax_expense", 1),
        "tax_refund_credit": Account("profit_and_loss", "total_tax_expense", -1, source="review"),
    }
    monkeypatch.setattr(dictionary, "load_accounts", lambda root: accounts)
    dictionary.copy_review_accounts(Path("unused"), company)
    for account, value in (("pbt", 1000), ("tax_expense", 100), ("tax_refund_credit", 20)):
        company.execute(
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) "
            "VALUES (?, 'FY25', 'FY25', 12, '2025-03-31', 'standalone', ?, 'test', 'user', "
            "'stated', 'r', now())",
            [account, value],
        )

    [(rate,)] = company.execute(
        "SELECT effective_tax_rate FROM metrics_wide WHERE period = 'FY25'"
    ).fetchall()

    assert rate == Decimal("0.080000")


def test_a_review_account_under_a_line_of_the_total_stands_in_only_without_that_line(
    company: duckdb.DuckDBPyConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    accounts = {
        "security_deposits": Account("balance_sheet", "other_current_assets", 1, source="review")
    }
    monkeypatch.setattr(dictionary, "load_accounts", lambda root: accounts)
    dictionary.copy_review_accounts(Path("unused"), company)
    figures = [("FY25", "inventories", 100), ("FY25", "security_deposits", 50),
               ("FY25", "total_current_liabilities", 100), ("FY24", "inventories", 100),
               ("FY24", "security_deposits", 50), ("FY24", "other_current_assets", 70),
               ("FY24", "total_current_liabilities", 100)]  # fmt: skip
    for period, account, value in figures:
        end = "2025-03-31" if period == "FY25" else "2024-03-31"
        company.execute(
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) "
            "VALUES (?, ?, ?, 12, ?, 'standalone', ?, 'test', 'user', 'stated', 'r', now())",
            [account, period, period, end, value],
        )

    ratios = dict(
        company.execute("SELECT period, current_ratio FROM metrics_wide ORDER BY period").fetchall()
    )

    assert ratios == {"FY24": Decimal("1.700000"), "FY25": Decimal("1.500000")}

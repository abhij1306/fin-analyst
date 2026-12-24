"""The quality of earnings checks (fin.fdd.qoe_checks, `fin fdd checks`, SPEC-22 item 11): stale
receivables beside the provision (unknown, not 0, with no provision ledger), one-off income,
general expense ledgers, cash conversion below the note level and the days; no severity."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.config import Display, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.fdd import qoe_checks
from fin.paths import company_db_path
from fin.playbook.resolve import Resolved
from fin.report import qoe_checks_section
from tests.qoe_fixtures import add_figures

D = Decimal
TB = [
    (6, "Indirect Expenses", "Sundry Expenses", 150000, 0),
    (7, "Indirect Expenses", "Miscellaneous Charges", 50000, 0),
    (8, "Indirect Expenses", "Rent", 400000, 0),
    (9, "Indirect Incomes", "Consulting Income", 0, 300000),
    (10, "Sales Accounts", "Software Sales", 0, 900000),
    (11, "Provisions", "Provision for Doubtful Debts", 0, 60000),
]
VOUCHERS = [
    (5, "Consulting Income", 0, 250000),
    (6, "Consulting Income", 0, 50000),
    (7, "Software Sales", 0, 400000),
    (8, "Software Sales", 0, 300000),
    (9, "Software Sales", 0, 200000),
]
OPEN_AT_31_MAR_2025 = [("2021-06-01", 80000), ("2024-12-01", 50000)]


def _file(con: Any, file_id: int, kind: str) -> None:
    con.execute(
        "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
        "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES "
        "(?, 1, ?, ?, ?, 'x', 'FY25', DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', "
        "'loaded', 'r', now())",
        [file_id, kind, f"{kind}.xlsx", str(file_id)],
    )


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("qoe") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(company_db_path(root, "acme"), "company")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 'open', 'r0', ?)",
            [utcnow()],
        )
        _file(con, 1, "trial_balance")
        _file(con, 2, "ledger_vouchers")
        _file(con, 3, "registers")
        for row, group, ledger, debit, credit in TB:
            con.execute(
                "INSERT INTO trial_balance VALUES (1, 'TB', ?, 'FY25', 'ledger', ?, NULL, ?, ?, "
                "?, 'r', NULL, NULL)",
                [row, group, ledger, debit, credit],
            )
        for row, ledger, debit, credit in VOUCHERS:
            con.execute(
                "INSERT INTO ledger_entries VALUES (2, 'LV', ?, ?, DATE '2024-09-30', 'Party', "
                "'Journal', ?, ?, ?, 'r', NULL, NULL)",
                [row, ledger, f"J{row}", debit, credit],
            )
        con.execute(
            "INSERT INTO recon_runs (recon_id, engagement_id, name, period, scope, left_file_id, "
            "threshold, input_hash, unmapped, run_id, created_at) VALUES (1, 1, "
            "'bank_vs_invoices', 'FY25', 'standalone', 3, 100000, 'h', 0, 'r', now())"
        )
        for n, (day, amount) in enumerate(OPEN_AT_31_MAR_2025, start=1):
            con.execute(
                "INSERT INTO recon_items (recon_id, item_no, kind) VALUES (1, ?, 'left_only')", [n]
            )
            con.execute(
                "INSERT INTO recon_match_lines VALUES (1, ?, 'invoice', 3, 'Sales', ?, 'CUST-1', "
                "CAST(? AS DATE), ?, 'INR', ?, ?)",
                [n, n + 1, day, f"INV-{n}", amount, amount],
            )
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
                "invoice_date, amount_inr, period, run_id) VALUES (3, 'Sales', ?, 'sales', "
                "'CUST-1', ?, CAST(? AS DATE), ?, 'FY25', 'r')",
                [n + 1, f"INV-{n}", day, amount],
            )
        con.execute("INSERT INTO recon_items (recon_id, item_no, kind) VALUES (1, 9, 'left_only')")
        con.execute(
            "INSERT INTO recon_match_lines VALUES (1, 9, 'bank', 4, 'S', 2, 'CUST-2', "
            "DATE '2024-05-01', 'RTGS', 'INR', 1, 1)"
        )
    add_figures(root)
    return root


def rules(years: int = 3, note: str = "0.70") -> dict[str, Resolved]:
    return {
        "stale_receivable_years": Resolved("stale_receivable_years", years, None, "fin's default"),
        "cash_conversion_note": Resolved("cash_conversion_note", D(note), None, "fin's default"),
    }


def checks(root: Path, **given: Any) -> dict[str, Any]:
    with connect(company_db_path(root, "acme")) as con:
        return qoe_checks.collect(con, rules(**given))


def test_stale_receivables_beside_an_unknown_provision(root: Path) -> None:
    stale = checks(root)["stale_receivables"]

    assert [(r["period"], r["stale_invoices"], r["stale_open_inr"]) for r in stale] == [
        ("FY25", 1, D("80000.00"))]  # fmt: skip
    assert stale[0]["provision_inr"] is None
    assert stale[0]["provision_less_stale"] is None
    assert "unknown, not 0" in stale[0]["note"]
    assert checks(root, years=5)["stale_receivables"][0]["stale_invoices"] == 0


def test_a_confirmed_provision_ledger_is_set_beside_the_stale_receivables(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO provision_ledgers (provision_id, ledger, kind, status, reason, run_id, "
            "changed_at) VALUES (1, 'Provision for Doubtful Debts', 'doubtful_debts', "
            "'confirmed', 'by name', 'r', now())"
        )
    stale = checks(root)["stale_receivables"][0]

    assert (stale["provision_inr"], stale["provision_less_stale"], stale["note"]) == (
        D("60000.00"), D("-20000.00"), None)  # fmt: skip


def test_one_off_income_and_general_expense_ledgers(root: Path) -> None:
    found = checks(root)

    assert [(r["ledger"], r["amount"], r["ledger_year"], r["share"]) for r in
            found["one_off_income"]] == [
        ("Consulting Income", D("250000.00"), D("300000.00"), D("0.833333"))]  # fmt: skip
    assert [(r["ledger"], r["amount"], r["source"]) for r in found["general_expenses"]] == [
        ("Sundry Expenses", D("150000.00"), "TB!6")]  # fmt: skip


def test_a_gain_ledger_mapped_to_a_net_gain_account_is_income(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO trial_balance VALUES (1, 'TB', 12, 'FY25', 'ledger', 'Indirect Incomes', "
            "NULL, 'Profit on Sale of IP', 0, 500000, 'r', NULL, NULL)"
        )
        con.execute(
            "INSERT INTO ledger_entries VALUES (2, 'LV', 12, 'Profit on Sale of IP', "
            "DATE '2025-03-20', 'Buyer', 'Journal', 'J12', 0, 500000, 'r', NULL, NULL)"
        )
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, statement, side, run_id, "
            "changed_at) VALUES ('Profit on Sale of IP', 'confirmed', 'net_gain_derecognition', "
            "'profit_and_loss', -1, 'r', now())"
        )

    found = checks(root)["one_off_income"]
    assert ("Profit on Sale of IP", "net_gain_derecognition", D("500000.00")) in [
        (r["ledger"], r["account"], r["amount"]) for r in found]  # fmt: skip


def test_cash_conversion_below_the_note_and_days_not_known(root: Path) -> None:
    found = checks(root)

    below = [r["period"] for r in found["cash_conversion"] if r["below"]]
    assert below == ["FY24", "FY25"]
    assert [r for r in checks(root, note="0.50")["cash_conversion"] if r["below"]] == []
    assert {r["receivable_days"] for r in found["days"]} == {None}
    text = qoe_checks.text(found)
    assert "below 0.70 (cash_conversion_note, fin's default)" in text
    assert "not known" in text
    assert "severity" not in text.lower()


def test_the_report_block_says_unknown_not_zero(root: Path) -> None:
    data = {"qoe_checks": checks(root), "stub": None}

    text = qoe_checks_section.section(data, Display("rupees", 0, "minus", "INR"))
    assert "Receivables open more than 3 years" in text
    assert "not known" in text
    assert "Consulting Income" in text
    assert "Sundry Expenses" in text

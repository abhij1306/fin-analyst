"""`fin plan` (SPEC-23 row 2): tb_vs_statements applies once its inputs are loaded, ran after it
runs, and is stale after a new load changes what it compares; `fin plan --json` prints one
object."""

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from fin.actor import USER
from fin.audit.logger import Run
from fin.cli import app
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence import ledgers, recon
from fin.diligence.sources import ingest_source
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from fin.services.plan import plan
from tests.tally_fixtures import BANK, CUSTOMERS, VENDORS, write_trial_balance

runner = CliRunner()

ACCOUNTS = {
    "Share Capital": "share_capital",
    VENDORS[0]: "trade_payables",
    VENDORS[1]: "trade_payables",
    "GST Payable": "other_current_liabilities",
    CUSTOMERS[0]: "trade_receivables",
    CUSTOMERS[1]: "trade_receivables",
    BANK: "cash",
    "Software Sales": "revenue",
    "Rent": "other_expenses",
    "Salaries": "employee_expense",
}
FIGURES = [
    ("balance_sheet", "share_capital", 500000),
    ("balance_sheet", "trade_payables", 180000),
    ("balance_sheet", "other_current_liabilities", 40000),
    ("balance_sheet", "trade_receivables", 300000),
    ("balance_sheet", "cash", 250000),
    ("balance_sheet", "total_assets", 550000),
    ("balance_sheet", "other_equity", -170000),
    ("profit_and_loss", "revenue", 1000000),
    ("profit_and_loss", "employee_expense", 950000),
    ("profit_and_loss", "other_expenses", 150000),
]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with the dictionary, company acme, its audited FY25 statement figures and an
    open engagement for FY25 with the stub FY26-YTD-SEP, made once: each test copies it."""
    root = tmp_path_factory.mktemp("template") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(dictionary_db_path(root), "dictionary")
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    load_seed(root, Run("init", {}, root))
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (1, 'fs.xlsx', 'x', 1, 'FY25', "
            "'standalone', 'loaded', 'x', 'r0', now())"
        )
        for raw_id, (statement, account, value) in enumerate(FIGURES, start=1):
            con.execute(
                "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, "
                "raw_label, raw_value_text, raw_unit, rupees_per_unit, run_id) "
                "VALUES (?, 1, 'BS', ?, ?, '', ?, '', '', 1, 'r0')",
                [raw_id, f"C{raw_id}", statement, account],
            )
            con.execute(
                "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, "
                "value, confirmed, run_id, period, period_months) VALUES (?, 1, ?, 'FY25', "
                "DATE '2025-03-31', 'standalone', ?, true, 'r0', 'FY25', 12)",
                [raw_id, account, value],
            )
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, "
            "status, opened_run_id, opened_at) VALUES ('FY25', 100000, 'FY26-YTD-SEP', "
            "DATE '2025-04-01', DATE '2025-09-30', 'open', 'r0', ?)",
            [utcnow()],
        )
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def run(root: Path, command: str = "test") -> Run:
    return Run(command, {}, root)


def load(root: Path, path: Path, kind: str) -> list[str]:
    return ingest_source(run(root), load_config(root), "acme", path, kind, None).lines


def rows(root: Path, sql: str) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def map_all(root: Path) -> None:
    proposals = [
        {"ledger": ledger, "account": account, "confidence": 0.9, "reason": "by name"}
        for ledger, account in ACCOUNTS.items()
    ]
    assert ledgers.propose(run(root), "acme", proposals) == len(ACCOUNTS)
    ids = [row["ledger_id"] for row in ledgers.list_ledgers(run(root), "acme")]
    ledgers.confirm(run(root), "acme", ids, actor=USER)


def tb_state(root: Path) -> dict[str, Any]:
    [row] = [
        r
        for r in plan(run(root), "acme")["reconciliations"]
        if r["name"] == recon.NAME and r["period"] == "FY25"
    ]
    return row


def test_plan_names_a_run_that_a_later_load_made_stale(root: Path, tmp_path: Path) -> None:
    assert tb_state(root)["state"] == "cannot run"
    assert tb_state(root)["needs"] == "a loaded trial balance"

    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    assert tb_state(root)["state"] == "applies"

    recon.tb_vs_statements(run(root), "acme", "FY25")
    ran = tb_state(root)
    assert ran["state"] == "ran"
    assert ran["run_id"]

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE source_files SET status = 'superseded' WHERE kind = 'trial_balance'")
    load(root, write_trial_balance(tmp_path / "tb2.xlsx", plant=True), "trial_balance")

    stale = tb_state(root)
    assert stale["state"] == "stale"
    assert stale["run_id"] == ran["run_id"]


def test_plan_json_is_one_object_and_text_names_each_state(root: Path) -> None:
    result = runner.invoke(app, ["plan", "acme", "--json"], env={"FIN_DATA_DIR": str(root)})

    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["company"] == "acme"
    assert {r["state"] for r in data["reconciliations"]} <= {
        "applies",
        "cannot run",
        "ran",
        "stale",
    }
    assert data["rules"]

    text = runner.invoke(app, ["plan", "acme"], env={"FIN_DATA_DIR": str(root)})
    assert text.exit_code == 0, text.output
    assert "tb_vs_statements FY25: cannot run: needs a loaded trial balance" in text.stdout

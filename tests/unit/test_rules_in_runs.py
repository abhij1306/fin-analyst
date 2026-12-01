"""SPEC-23 row 4 on runs: with `revenue_timing = invoice_date` the recast and the sales cut-off
have nothing to recast and say so, naming the playbook entry; the engagement's credit terms (120
days) decide which credit notes cp_credit_note flags on the mock company."""

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from fin.actor import USER
from fin.audit.logger import Run
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence.sources import ingest_source
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from fin.playbook.entries import NewEntry
from fin.reconcile import run_new
from fin.reconcile.recast_run import run_recast
from fin.services import forensic as forensic_services
from fin.services import playbook as playbook_services
from mock.generator import data_counterparty as cp
from tests.register_fixtures import sales_line, write_registers
from tests.tally_fixtures import CUSTOMERS
from tests.unit import forensic_mock as fm

DAY = "2026-12-01"
AHEAD = {"Invoice Date": "25-03-2025", "Service Start Date": date(2025, 4, 1),
         "Service End Date": date(2026, 3, 31)}  # fmt: skip


def run(root: Path) -> Run:
    return Run("test", {}, root)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, run(root))
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25,FY26', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    registers = write_registers(
        tmp_path / "reg.xlsx", sales_extra=[sales_line(4, CUSTOMERS[0], 300000, **AHEAD)]
    )
    ingest_source(run(root), load_config(root), "acme", registers, "registers", None)
    return root


def cutoff_lines(root: Path) -> list[dict[str, Any]]:
    [result] = run_new(run(root), "acme", "sales_cutoff", "FY25")
    return result["lines"]


def test_revenue_on_invoice_date_leaves_nothing_to_recast_or_cut_off(root: Path) -> None:
    billed_ahead = [x for x in cutoff_lines(root) if x["level"] == "invoice"]
    new = NewEntry("Revenue on invoice date", "we book revenue when we invoice", "revenue", "acme",
                   "revenue_timing", "invoice_date", date=DAY)  # fmt: skip
    assert playbook_services.add_entry(root, new, via="cli", actor=USER).ok
    nothing = (
        f"recognised on invoice date (playbook P-001, the user's words, {DAY}): nothing to recast"
    )

    results = run_recast(run(root), "acme", None)
    after = cutoff_lines(root)

    assert [x["key"] for x in billed_ahead] == ["INV-1004"]
    assert [r["adjustment"] for r in results] == [nothing, nothing]
    assert all(x["note"] == nothing for r in results for x in r["lines"] if x["level"] == "period")
    assert [(x["level"], x["kind"], x["note"]) for x in after] == [
        ("coverage", "not_reconciled", nothing)
    ]


def test_credit_terms_of_120_days_flag_the_day_100_credit_note(tmp_path: Path) -> None:
    root = fm.build(tmp_path / "data", registers=True)
    with connect(company_db_path(root, fm.COMPANY), write=True) as con:
        con.execute("UPDATE engagement SET invoice_due_days = 120")
    forensic_services.run_tests(root, fm.COMPANY, via="cli", actor=USER)

    flags = [
        f for f in forensic_services.read_flags(fm.run(root), root, fm.COMPANY)
        if f["test"] == "cp_credit_note" and f["period"] == "FY24"
    ]  # fmt: skip

    near_note = cp.CREDIT_NOTES[1][1]
    assert len(flags) == 1
    assert near_note in flags[0]["reason"]
    assert "within the engagement's credit terms of 120 days" in flags[0]["reason"]

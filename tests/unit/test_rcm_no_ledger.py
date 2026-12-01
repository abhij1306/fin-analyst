"""rcm when the books have no RCM ledger (RE-3) on the synthetic set of tests/gst_fixtures.py: once
the user has confirmed the tax ledgers and none is rcm, a GSTR-3B RCM liability is a return-only
line (left_only), not a refusal; before the tax ledgers are confirmed it still refuses (E840)."""

from pathlib import Path

import pytest

from fin.actor import USER
from fin.audit.errors import ReconCannotRun
from fin.audit.logger import Run
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence.sources import ingest_source
from fin.fdd import tax_ledgers
from fin.map.dictionary import load_seed
from fin.paths import company_db_path, dictionary_db_path
from fin.reconcile import run_new
from tests.gst_fixtures import CLASSES, write_gst_set


def run(root: Path) -> Run:
    return Run("test", {}, root)


@pytest.fixture
def loaded(tmp_path: Path) -> Path:
    root = tmp_path / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, "acme"), "company")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    files = write_gst_set(tmp_path)
    for key, kind, profile in (
        ("tb", "trial_balance", None),
        ("lv", "ledger_vouchers", None),
        ("registers", "registers", None),
        ("gstr3b", "gst", "gstr3b"),
    ):
        ingest_source(run(root), load_config(root), "acme", files[key], kind, profile)
    return root


def test_a_return_rcm_liability_with_no_rcm_ledger_is_a_return_only_line(loaded: Path) -> None:
    fin_run = run(loaded)
    with pytest.raises(ReconCannotRun, match="no ledger is confirmed as rcm"):
        run_new(fin_run, "acme", "rcm", "FY25")

    proposals = [
        {"ledger": k, "class": v, "confidence": 0.9, "reason": "by name"}
        for k, v in CLASSES.items()
        if v != "rcm"
    ]
    tax_ledgers.propose(run(loaded), "acme", proposals)
    ids = [r["tax_ledger_id"] for r in tax_ledgers.list_rows(run(loaded), "acme")]
    tax_ledgers.confirm(run(loaded), "acme", ids, actor=USER)

    [result] = run_new(run(loaded), "acme", "rcm", "FY25")

    odd = [x for x in result["lines"] if x["kind"] != "matched"]
    assert [(x["key"], x["kind"], x["left_amount"], x["right_amount"]) for x in odd] == [
        ("2024-05 rcm_liability", "left_only", 18000, None)
    ]
    assert "the books have no RCM ledger" in odd[0]["note"]

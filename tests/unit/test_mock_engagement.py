"""The engagement of mock/EXPECTED.md ("One engagement on the FY24 documents: ..."): investor and
seller EBITDA from the walk sheet, the margin bridge, the databook's Checks and manifest, a saved
metric, a saved check and the data pack list as a data-folder template, against the figures
`mock.generator.engagement_extra` computes from the books, statements and registers."""

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.actor import USER
from fin.audit.logger import Run
from fin.cli import app
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import ledgers
from fin.diligence.requests import request_list
from fin.diligence.sources import ingest_source
from fin.map.dictionary import load_seed
from fin.paths import audit_db_path, company_db_path, dictionary_db_path
from mock.generator import data as d
from mock.generator import engagement_extra as ex
from mock.generator import register_expected as rx

pytestmark = pytest.mark.timeout(300)
runner = CliRunner()
CO = d.CODE
MOCK = Path(__file__).resolve().parents[2] / "mock"
ROOM = MOCK / "dataroom"
EXTRA = MOCK / "extra"


def fin(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return result.output


def query(root: Path, sql: str) -> list[dict]:  # type: ignore[type-arg]
    with connect(company_db_path(root, CO)) as con:
        return fetch_dicts(con, sql)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("engagement") / "data"
    root.mkdir()
    write_default_config(root)
    config_file = root / "config.toml"
    text = config_file.read_text(encoding="utf-8")
    config_file.write_text(text.replace('gates = "on"', 'gates = "off"'), encoding="utf-8")
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir()
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, CO), "company")
    with connect(company_db_path(root, CO), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, stub, stub_start, stub_end, status, "
            "opened_run_id, opened_at) VALUES (?, ?, ?, ?, ?, 'open', 'r0', ?)",
            [",".join(d.ANNUAL), d.QUERY_THRESHOLD, d.STUB, *d.PERIODS[d.STUB], utcnow()],
        )
    run, config = Run("test", {}, root), load_config(root)
    tb = ROOM / "01_company" / "trial_balances" / ex.TB_FILE
    ingest_source(run, config, CO, tb, "trial_balance", None)
    registers = ROOM / "01_company" / "billing" / "corvane_registers_fy23_to_fy26_h1.xlsx"
    ingest_source(run, config, CO, registers, "registers", None)
    found = ledgers.list_ledgers(run, CO)
    ledgers.propose(run, CO, [
        {"ledger": r["ledger"], "account": d.LEDGERS[r["ledger"]][1], "confidence": 0.9,
         "reason": "by name"} for r in found if r["ledger"] in d.LEDGERS
    ])  # fmt: skip
    ledgers.confirm(run, CO, [r["ledger_id"] for r in found], actor=USER)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FIN_DATA_DIR", str(root))
        fin("ingest", CO, str(ROOM / "02_auditor" / ex.STATEMENTS_FILE))
        fin("adjust", "import", CO, str(EXTRA / ex.WALK_FILE))
        ids = [str(r["adj_id"]) for r in query(root, "SELECT adj_id FROM adjustments")]
        fin("adjust", "accept", CO, *ids)
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = Path(shutil.copytree(template, tmp_path / "data"))
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


def test_investor_and_seller_ebitda(root: Path) -> None:
    views = {r["description"]: r["view"] for r in query(root, "SELECT * FROM adjustments")}
    for _, what, *_, view in ex.r.VIEW_ROWS:
        assert views[what] == view
    columns = ("reported_ebitda", "adjusted_ebitda", "investor_ebitda", "seller_ebitda")
    rows = query(root, "SELECT * FROM adjusted_ebitda WHERE scope = 'standalone'")
    found = {r["period"]: {k: r[k] for k in columns} for r in rows}
    for period in ("FY23", ex.PERIOD):
        assert found[period] == {k: Decimal(v) for k, v in ex.totals(period).items()}


def test_the_margin_bridge_steps_two_to_four(root: Path) -> None:
    rows = query(root, "SELECT * FROM margin_bridge WHERE period = 'FY24' AND step > 1")
    found = [(r["name"], r["revenue"], r["cost"]) for r in rows]
    assert found == ex.margin_bridge()
    for r in rows:
        assert r["margin"] == r["revenue"] - r["cost"]
        assert r["margin_share"] == rx.div6(r["margin"], r["revenue"])
    assert {r["class"] for r in rows} == {"confirmed"}


def test_the_databook_checks_and_manifest(root: Path) -> None:
    fin("databook", CO)
    fin("databook", CO)
    manifests = sorted((root / "exports" / CO / "databook").glob("*/manifest.json"))
    assert len(manifests) == 2
    first, second = (json.loads(p.read_text(encoding="utf-8")) for p in manifests)
    assert first["data_hash"] == second["data_hash"]
    assert first["checks_not_zero"] == 0
    assert first["sheets"][-1] == "Checks"
    assert (root / first["databook"]).is_file()
    checks = {(r["check_no"], r["period"], r["basis"]): r for r in query(
        root, "SELECT * FROM databook_checks")}  # fmt: skip
    for period in ("FY23", ex.PERIOD):
        for view in ("investor", "seller"):
            row = checks[(1, period, view)]
            assert (row["status"], row["total"]) == ("0", ex.totals(period)[f"{view}_ebitda"])
        row = checks[(3, period, "audited")]
        assert (row["status"], row["parts"]) == ("0", rx.invoiced(rx.data_room())[period])
    assert checks[(3, "FY25", "audited")]["status"] == "not computed"
    assert {r["status"] for (n, *_), r in checks.items() if n == 5} == {"0"}


def test_a_saved_metric(root: Path) -> None:
    name, formula = ex.METRIC
    fin("metric", "propose", name, formula, "--unit", "ratio", "--label", "Licence cost to revenue",
        "--category", "profitability", "--definition", "Licence purchases over revenue",
        "--company", CO)  # fmt: skip
    fin("metric", "confirm", name, "--company", CO)
    rows = query(root, f"SELECT period, value FROM metrics WHERE metric = '{name}' "
                 "AND scope = 'standalone'")  # fmt: skip
    found = {r["period"]: Decimal(str(r["value"])) for r in rows}
    assert found == ex.metric()


def test_a_saved_check(root: Path) -> None:
    sql = str(EXTRA / ex.CHECK_FILE)
    fin("check", "propose", CO, ex.CHECK_NAME, "--sql", sql, "--definition",
        "Invoices billed before their service started")  # fmt: skip
    fin("check", "confirm", CO, ex.CHECK_NAME)
    fin("forensic", "run", CO)
    rows = query(root, f"SELECT period, reason, amount FROM forensic_flags "
                 f"WHERE test = 'check:{ex.CHECK_NAME}'")  # fmt: skip
    found = sorted((r["period"], r["reason"].split()[1], r["amount"]) for r in rows)
    assert found == ex.check_flags()


def test_the_data_pack_template_drives_the_requests(root: Path) -> None:
    fin("template", "propose", "data_pack", "--from", str(EXTRA / ex.PACK_FILE))
    fin("template", "confirm", "data_pack")
    result = request_list(Run("test", {}, root), CO)
    assert "the data folder's list" in result["list"]
    found = {r["item"]: (r["status"], r["missing_periods"] if r["status"] == "partly" else [])
             for r in result["items"]}  # fmt: skip
    assert found == ex.requests()

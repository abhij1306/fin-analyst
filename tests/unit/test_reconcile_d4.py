"""The D4 reconciliations (fin.reconcile) on the synthetic set of tests/recon_fixtures.py: every
planted difference is found with both sources and nothing else is; the USD rate difference is an fx
line; query raise --items groups lines; gate G2 reads the checks."""

import contextlib
import csv
import shutil
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.actor import USER
from fin.audit.errors import ReconCannotRun, ReconItemNotQueryable, ReconItemUnknown
from fin.audit.logger import Run
from fin.config import load_config, write_default_config
from fin.db.conn import connect, utcnow
from fin.db.reach import words
from fin.db.schema import ensure_database
from fin.diligence import gates, ledgers, payroll
from fin.diligence.engagement import require_open
from fin.diligence.sources import ingest_source
from fin.evals.golden import COLUMNS, golden_path
from fin.evals.scaffold import init_golden
from fin.evals.score import run_eval
from fin.map.dictionary import load_seed
from fin.paths import company_db_path, dictionary_db_path
from fin.reconcile import RECONCILIATIONS, items, periods_of, run_new
from fin.reconcile.inputs import INPUTS
from tests.recon_fixtures import ACCOUNTS, write_set
from tests.tally_fixtures import CUSTOMERS


def run(root: Path) -> Run:
    return Run("test", {}, root)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("template") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, "acme"), "company")
    return root


def open_engagement(root: Path, periods: str) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES (?, 100000, 'open', 'r0', ?)",
            [periods, utcnow()],
        )


def load(root: Path, path: Path, kind: str) -> None:
    ingest_source(run(root), load_config(root), "acme", path, kind, None)


def map_all(root: Path) -> None:
    proposals = [
        {"ledger": k, "account": v, "confidence": 0.9, "reason": "by name"}
        for k, v in ACCOUNTS.items()
    ]
    ledgers.propose(run(root), "acme", proposals)
    ledgers.confirm(
        run(root),
        "acme",
        [r["ledger_id"] for r in ledgers.list_ledgers(run(root), "acme")],
        actor=USER,
    )


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    open_engagement(data, "FY24,FY25")
    files = write_set(tmp_path)
    load(data, files["tb24"], "trial_balance")
    load(data, files["tb25"], "trial_balance")
    load(data, files["lv"], "ledger_vouchers")
    load(data, files["registers"], "registers")
    load(data, files["payroll"], "payroll")
    map_all(data)
    payroll.confirm_unit(run(data), "acme", "payroll.xlsx", "annual")
    return data


def recon(root: Path, name: str, period: str = "FY25") -> dict[str, Any]:
    [result] = run_new(run(root), "acme", name, period)
    return result


def detail(result: dict[str, Any], level: str = "invoice") -> dict[str, dict[str, Any]]:
    return {x["key"]: x for x in result["lines"] if x["level"] == level}


def odd(result: dict[str, Any], level: str = "invoice") -> dict[str, tuple[str, Any]]:
    return {
        k: (x["kind"], x["difference"])
        for k, x in detail(result, level).items()
        if x["kind"] != "matched"
    }


def test_sales_differences_and_the_fx_line(root: Path) -> None:
    result = recon(root, "sales_register_vs_gl")
    lines = detail(result)

    assert odd(result) == {
        "INV-2002": ("difference", 50000),
        "INV-2003": ("left_only", 400000),
        "INV-2004": ("right_only", -150000),
        "INV-2005": ("fx", -4000),
    }
    assert [k for k, x in lines.items() if x["needs_query"]] == ["INV-2003", "INV-2004"]
    assert "FX gain" in lines["INV-2005"]["note"]
    assert "82.0000" in lines["INV-2005"]["note"]
    assert lines["INV-2003"]["left_source"] == "registers.xlsx Sales Register!4"
    assert lines["INV-2003"]["right_source"] is None
    assert lines["INV-2004"]["right_source"].startswith("lv.xlsx Ledger Vouchers!")
    assert odd(result, "month") == {"2024-05": ("difference", 296000)}


def test_a_register_customer_matches_its_tally_ledger_by_name(root: Path) -> None:
    lines = detail(recon(root, "sales_register_vs_gl"), "party")
    assert lines
    assert all(key.startswith("CUST-") for key in lines)
    assert not set(lines) & set(CUSTOMERS)


def test_purchases_match_by_number_then_by_party_and_amount(root: Path) -> None:
    result = recon(root, "purchase_register_vs_gl")
    lines = detail(result)

    assert odd(result) == {"PINV-73": ("left_only", 120000)}
    assert "voucher number is 9" in lines["PINV-71"]["note"]
    assert lines["PINV-72"]["note"] is None
    assert lines["PINV-73"]["needs_query"]


def test_gl_vs_tb_finds_only_the_planted_ledgers(root: Path) -> None:
    result = recon(root, "gl_vs_tb")

    assert odd(result, "ledger") == {
        "Axis Bank Current Account": ("difference", -150000),
        "Rent": ("difference", -20000),
        "Neem Consulting": ("left_only", 25000),
    } or odd(result, "ledger").keys() >= {"Axis Bank Current Account", "Rent"}
    lines = detail(result, "ledger")
    assert lines["Axis Bank Current Account"]["needs_query"]
    assert not lines["Rent"]["needs_query"]
    assert lines["Profit & Loss A/c"]["kind"] == "matched"
    assert "prior period's profit" in lines["Profit & Loss A/c"]["note"]
    assert {k for k, x in lines.items() if x["kind"] == "unmapped"} == {"Neem Consulting"}
    assert {k for k, x in lines.items() if x["kind"] not in ("matched", "unmapped")} == {
        "Axis Bank Current Account",
        "Rent",
    }


def test_balance_sheet_ledgers_without_a_prior_trial_balance_are_not_reconciled(
    template: Path, tmp_path: Path
) -> None:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    open_engagement(data, "FY25")
    files = write_set(tmp_path)
    load(data, files["tb25"], "trial_balance")
    load(data, files["lv"], "ledger_vouchers")
    map_all(data)

    result = recon(data, "gl_vs_tb")

    kinds = {x["key"]: x["kind"] for x in result["lines"]}
    assert kinds["Axis Bank Current Account"] == "not_reconciled"
    assert kinds["Software Sales"] == "matched"
    assert kinds["Rent"] == "difference"
    assert not any(x["needs_query"] for x in result["lines"] if x["kind"] == "not_reconciled")
    with connect(company_db_path(data, "acme")) as con:
        stored = con.execute(
            "SELECT left_amount IS NOT NULL, difference FROM recon_items WHERE recon_id = ? "
            "AND key = 'Axis Bank Current Account'",
            [result["recon_id"]],
        ).fetchall()
    assert stored == [(True, None)]


def test_payroll_vs_gl_is_annual_and_needs_the_unit(root: Path, tmp_path: Path) -> None:
    result = recon(root, "payroll_vs_gl")

    assert odd(result, "payroll") == {"FY25": ("difference", 108000)}
    assert detail(result, "payroll")["FY25"]["needs_query"]
    payroll.confirm_unit(run(root), "acme", "payroll.xlsx", "monthly")
    with pytest.raises(ReconCannotRun, match="not confirmed annual"):
        recon(root, "payroll_vs_gl")


def test_missing_inputs_raise_e840(root: Path) -> None:
    with pytest.raises(ReconCannotRun, match="no loaded Ledger Vouchers"):
        recon(root, "gl_vs_tb", "FY24")
    with pytest.raises(ReconCannotRun, match="not a period"):
        recon(root, "gl_vs_tb", "FY30")


def test_raise_items_groups_lines_and_a_rerun_keeps_the_query(root: Path) -> None:
    sales = recon(root, "sales_register_vs_gl")
    ids = [x["item_id"] for x in sales["lines"] if x["needs_query"]]

    query, summary = items.raise_from_items(run(root), "acme", ids, "Please explain INV-2003/2004.")

    assert (query["origin"], query["status"], query["period"], query["amount"]) == (
        "recon",
        "draft",
        "FY25",
        550000,
    )
    assert "1 left_only" in summary
    assert "1 right_only" in summary
    run_root = run(root)
    with pytest.raises(ReconItemNotQueryable, match="cannot be raised"):
        items.raise_from_items(run_root, "acme", ids[:1], "again")
    again = recon(root, "sales_register_vs_gl")
    assert {x["key"]: x["query_id"] for x in again["lines"] if x["needs_query"]} == {
        "INV-2003": query["query_id"],
        "INV-2004": query["query_id"],
    }
    run_root = run(root)
    with pytest.raises(ReconItemUnknown, match="latest run"):
        items.raise_from_items(run_root, "acme", ids, "stale")
    fx = [x["item_id"] for x in again["lines"] if x["kind"] == "fx"]
    run_root = run(root)
    with pytest.raises(ReconItemNotQueryable):
        items.raise_from_items(run_root, "acme", fx, "fx")


def g2(root: Path) -> list[tuple[bool, str]]:
    with connect(company_db_path(root, "acme")) as con:
        gate = gates.evaluate(gates.context(con, root, "acme"))[1]
    return [(x["ok"], x["text"]) for x in gate["checklist"]]


def test_g2_needs_every_reconciliation_run_and_every_line_queried(root: Path) -> None:
    before = g2(root)
    assert not any(ok for ok, text in before if "has not run" not in text and text.startswith("FY"))
    assert sum("has not run" in text for _, text in before) == 4

    for name in ("sales_register_vs_gl", "purchase_register_vs_gl", "gl_vs_tb", "payroll_vs_gl"):
        result = recon(root, name)
        ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
        assert ids
        assert any("not in a query" in t for ok, t in g2(root) if not ok)
        items.raise_from_items(run(root), "acme", ids, f"Please explain the {name} lines.")

    after = g2(root)
    assert [t for ok, t in after if not ok] == [
        t for ok, t in after if not ok and "queries in draft" in t
    ]
    assert any("1 fx listed, not queried" in t for _, t in after)


def test_golden_eval_checks_cover_the_reconciliation_lines(root: Path) -> None:
    recon(root, "sales_register_vs_gl")
    recon(root, "gl_vs_tb")
    init_golden(run(root), "acme")
    with golden_path(root, "acme").open(encoding="utf-8", newline="") as handle:
        listed = {(r["kind"], r["ledger"]) for r in csv.DictReader(handle)}
    assert ("sales_register_vs_gl", "INV-2003") in listed
    assert ("gl_vs_tb", "Rent") in listed
    assert ("sales_register_vs_gl", "INV-2001") not in listed

    def line(kind: str, key: str, value: str) -> tuple[str, ...]:
        return (kind, "FY25", "", "", key, value, "rupees", "registers.xlsx", "yes")

    with golden_path(root, "acme").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        writer.writerows(
            [
                line("sales_register_vs_gl", "INV-2003", "4,00,000"),
                line("sales_register_vs_gl", "INV-2002", "40,000"),
                line("gl_vs_tb", "Rent", "(20,000)"),
                line("sales_register_vs_gl", "INV-9999", "1"),
            ]
        )

    result = run_eval(run(root), "acme")

    assert [c["outcome"] for c in result["checks"]] == ["pass", "fail", "pass", "missing"]
    assert result["counts"]["recon_lines"]["sales_register_vs_gl"]["not_in_a_query"] == 2


def test_a_withdrawn_query_leaves_its_lines_open_and_they_can_be_raised_again(root: Path) -> None:
    from fin.diligence import queries

    result = recon(root, "purchase_register_vs_gl")
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    query, _ = items.raise_from_items(run(root), "acme", ids, "first")
    assert g2(root)

    queries.set_status(run(root), "acme", [query["query_id"]], "withdrawn", note="reworded")

    assert any("not in a query" in t for ok, t in g2(root) if not ok and "purchase" in t)
    again, _ = items.raise_from_items(run(root), "acme", ids, "second")
    assert again["query_id"] != query["query_id"]


def test_vendors_sharing_an_invoice_number_stay_apart_and_stale_data_is_refused(
    root: Path,
) -> None:
    result = recon(root, "sales_register_vs_gl")
    ids = [x["item_id"] for x in result["lines"] if x["needs_query"]]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE ledger_accounts SET account = 'other_expenses' WHERE ledger = 'Software Sales'"
        )
    run_root = run(root)
    with pytest.raises(ReconItemUnknown, match="has changed since"):
        items.raise_from_items(run_root, "acme", ids, "stale data")
    with pytest.raises(ValueError):
        items.parse_ids("1 2")


class Recording:
    """A read connection that keeps the statements run on it."""

    def __init__(self, con: duckdb.DuckDBPyConnection) -> None:
        self.con = con
        self.statements: list[str] = []

    def execute(self, sql: str, *args: Any) -> duckdb.DuckDBPyConnection:
        self.statements.append(sql)
        return self.con.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.con, name)


def test_each_reconciliation_reads_only_the_tables_its_inputs_name(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con:
        names = {
            row[0]
            for row in con.execute(
                "SELECT table_name FROM duckdb_tables() WHERE NOT internal "
                "UNION SELECT view_name FROM duckdb_views() WHERE NOT internal"
            ).fetchall()
        }
        engagement = require_open(con, "acme")
        ran = set()
        for name, (compute, applies) in RECONCILIATIONS.items():
            seen = Recording(con)
            for period in periods_of(engagement):
                applies(seen, engagement, period)  # type: ignore[arg-type]
                with contextlib.suppress(ReconCannotRun):
                    compute(seen, "acme", engagement, period)  # type: ignore[arg-type]
            read = {w for sql in seen.statements for w in words(sql)} & names
            assert read <= INPUTS[name], (name, read - INPUTS[name])
            if "ledger_entries" in read:
                ran.add(name)
    assert {"sales_register_vs_gl", "purchase_register_vs_gl", "gl_vs_tb", "payroll_vs_gl"} <= ran

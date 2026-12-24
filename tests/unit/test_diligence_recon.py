"""Ledger mapping (fin.diligence.ledgers), fin.reconcile.tb_vs_statements, the stub and
G1's trial balance checks (fin.diligence.tb_checks) on a synthetic Tally trial balance: a planted
account difference at or above the threshold becomes a draft query, one below it is listed, and a
stub loads labelled unaudited."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from fin.actor import USER
from fin.audit.errors import InvalidMapping, ReconCannotRun, ReconNotPossible, SourcePeriodInvalid
from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import gates, ledgers, queries
from fin.diligence.engagement import open_engagement
from fin.diligence.stub import parse_stub
from fin.map.dictionary import load_accounts
from fin.paths import audit_db_path, company_db_path
from fin.periods import Calendar
from fin.reconcile import run_new, tb_queries
from fin.reconcile import tb_vs_statements as tb
from tests.helpers import rows, run
from tests.tally_fixtures import (
    CUSTOMERS,
    VENDORS,
    VOUCHERS,
    write_ledger_vouchers,
    write_trial_balance,
)
from tests.unit.recon_fixtures import ACCOUNTS, load, make_template, map_all

APRIL = Calendar(4, [])


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_template(tmp_path_factory)


def g1_lines(root: Path) -> list[tuple[bool, str]]:
    with connect(company_db_path(root, "acme")) as con:
        [g1, *_] = gates.evaluate(gates.context(con, root, "acme"))
    shown = [(line["ok"], line["text"]) for line in g1["checklist"]]
    return [line for line in shown if not line[1].startswith("no figures ")][3:]


def test_the_stub_is_the_year_to_date_after_the_last_period() -> None:
    stub = parse_stub("fy27-ytd-sep", ["FY25", "FY26"], APRIL)
    assert (stub.name, stub.start.isoformat(), stub.end.isoformat()) == (
        "FY27-H1",
        "2026-04-01",
        "2026-09-30",
    )
    assert parse_stub("FY27-H1", ["FY26"], APRIL) == stub
    assert parse_stub("FY27-YTD-JAN", ["FY26"], APRIL).name == "FY27-YTD-JAN"
    assert parse_stub("FY27-YTD-JAN", ["FY26"], APRIL).end.isoformat() == "2027-01-31"
    for text, problem in (
        ("FY28-YTD-SEP", "right after the last annual period FY26"),
        ("FY27-YTD-MAR", "that is the annual period FY27"),
        ("FY27-SEP", "not a stub period"),
    ):
        with pytest.raises(ValueError, match=problem):
            parse_stub(text, ["FY26"], APRIL)


def test_open_with_a_stub_and_a_bad_stub_is_e808(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE engagement SET status = 'closed'")
    run_root = run(root)
    with pytest.raises(SourcePeriodInvalid, match="FY26"):
        open_engagement(run_root, "acme", ["FY24", "FY25"], "FY27-H1")

    row = open_engagement(run(root), "acme", ["FY24", "FY25"], "FY26-H1")

    assert (row["stub"], str(row["stub_start"]), str(row["stub_end"])) == (
        "FY26-H1",
        "2025-04-01",
        "2025-09-30",
    )


def test_ledgers_are_proposed_then_confirmed_only_by_review(root: Path, tmp_path: Path) -> None:
    lines = load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    assert lines[-1] == "10 new ledgers waiting for an account (`fin map ledgers acme`)"
    run_root = run(root)
    with pytest.raises(InvalidMapping, match="unknown account 'sales'"):
        ledgers.propose(
            run_root,
            "acme",
            [{"ledger": "Rent", "account": "sales", "confidence": 1, "reason": ""}],
        )
    run_root = run(root)
    with pytest.raises(InvalidMapping, match="cash_flow account"):
        ledgers.propose(
            run_root,
            "acme",
            [{"ledger": "Rent", "account": "cfo", "confidence": 1, "reason": ""}],
        )

    proposals = [{"ledger": "Rent", "account": "other_expenses", "confidence": 0.9, "reason": "r"}]
    ledgers.propose(run(root), "acme", proposals)

    assert rows(root, "SELECT status, count(*) FROM ledger_accounts GROUP BY ALL ORDER BY 1") == [
        ("pending", 9),
        ("proposed", 1),
    ]
    [rent] = [r for r in ledgers.list_ledgers(run(root), "acme", True) if r["ledger"] == "Rent"]
    assert ledgers.format_ledger(rent) == (
        f"ledger #{rent['ledger_id']} [proposed] 'Rent' in Indirect Expenses (trial balance) "
        "-> other_expenses (confidence 0.9): r"
    )
    run_root = run(root)
    with pytest.raises(InvalidMapping, match="has no proposed account"):
        ledgers.confirm(run_root, "acme", [rent["ledger_id"], rent["ledger_id"] - 1], actor=USER)
    [confirmed] = ledgers.confirm(run(root), "acme", [rent["ledger_id"]], actor=USER)
    assert (confirmed["status"], confirmed["account"], confirmed["side"]) == (
        "confirmed",
        "other_expenses",
        1,
    )
    run_root = run(root)
    with pytest.raises(InvalidMapping, match="only the user changes it"):
        ledgers.propose(run_root, "acme", proposals)


def test_account_sides_follow_the_dictionary_tree(root: Path) -> None:
    accounts = load_accounts(root)
    sides = {name: ledgers.side(accounts, name) for name in set(ACCOUNTS.values())}
    assert sides == {
        "share_capital": -1,
        "trade_payables": -1,
        "other_current_liabilities": -1,
        "trade_receivables": 1,
        "cash": 1,
        "revenue": -1,
        "other_expenses": 1,
        "employee_expense": 1,
    }


def test_tb_vs_statements_queries_a_difference_at_the_threshold_and_lists_one_below(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")

    [unmapped] = run_new(run(root), "acme", tb.NAME, None)
    assert len(unmapped["unmapped"]) == 10
    assert unmapped["drafted"] == []
    assert rows(root, "SELECT count(*) FROM accountant_queries") == [(0,)]

    map_all(root)
    [result] = run_new(run(root), "acme", tb.NAME, "FY25")

    lines = {line["account"]: line for line in result["lines"]}
    assert {a: (line["kind"], line["difference"]) for a, line in lines.items()} == {
        "share_capital": ("matched", 0),
        "other_equity": ("matched", 0),
        "trade_payables": ("matched", 0),
        "other_current_liabilities": ("matched", 0),
        "trade_receivables": ("matched", 0),
        "cash": ("matched", 0),
        "revenue": ("difference", Decimal("-100000.00")),
        "employee_expense": ("matched", 0),
        "other_expenses": ("difference", Decimal("-30000.00")),
    }
    assert lines["other_expenses"]["query_id"] is None
    assert lines["trade_payables"]["left_source"] == "tb.xlsx Trial Balance!10, 11"
    assert lines["other_equity"]["left_source"] == (
        "the year's profit from 3 profit and loss ledgers"
    )
    queries = rows(
        root,
        "SELECT query_id, origin, status, period, scope, amount, sources, question "
        "FROM accountant_queries",
    )
    assert queries == [
        (
            lines["revenue"]["query_id"],
            "recon",
            "draft",
            "FY25",
            "standalone",
            Decimal("100000.00"),
            "tb.xlsx Trial Balance!21; fs.xlsx BS!C8",
            "FY25: the trial balance ledgers mapped to revenue total ₹900,000.00; the audited "
            "standalone statement shows ₹1,000,000.00 (difference -₹100,000.00). Please explain "
            "the difference.",
        )
    ]
    text = tb_queries.format_result(result)
    assert "9 accounts, 7 matched, 1 at or above the threshold, 1 below it (listed)" in text
    assert (
        "difference other_expenses: trial balance ₹120,000.00, statements ₹150,000.00, "
        "difference -₹30,000.00 (below the threshold)" in text
    )

    [again] = run_new(run(root), "acme", tb.NAME, None)
    assert (again["drafted"], again["kept"]) == ([], [lines["revenue"]["query_id"]])
    assert rows(root, "SELECT count(*) FROM accountant_queries") == [(1,)]

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE accountant_queries SET status = 'withdrawn'")
    [after] = run_new(run(root), "acme", tb.NAME, None)
    assert after["kept"] == []
    assert len(after["drafted"]) == 1


def test_a_draft_whose_difference_is_gone_is_listed_stale_and_never_withdrawn(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    [first] = run_new(run(root), "acme", tb.NAME, None)
    [query_id] = first["drafted"]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE facts SET value = 900000 WHERE account = 'revenue'")

    [again] = run_new(run(root), "acme", tb.NAME, None)

    assert (again["drafted"], again["kept"], again["stale"]) == ([], [], [query_id])
    text = tb_queries.format_result(again)
    assert (
        f"stale queries (their line changed or is gone since; nothing was withdrawn): #{query_id}"
        in text
    )
    assert rows(root, "SELECT status FROM accountant_queries") == [("draft",)]


def test_the_user_withdraws_every_stale_query_in_one_step(root: Path, tmp_path: Path) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    run_new(run(root), "acme", tb.NAME, None)
    withdraw = ["query", "withdraw", "acme", "--stale", "--reason", "basis changed"]
    env = {"FIN_DATA_DIR": str(root)}
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir(exist_ok=True)
    kept = CliRunner().invoke(app, withdraw, env=env)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE facts SET value = 900000 WHERE account = 'revenue'")
    run_new(run(root), "acme", tb.NAME, None)
    dropped = CliRunner().invoke(app, withdraw, env=env)
    both = CliRunner().invoke(app, [*withdraw, "1"], env=env)

    assert "no stale queries: nothing withdrawn" in kept.output
    assert dropped.exit_code == 0, dropped.output
    assert rows(root, "SELECT status FROM accountant_queries") == [("withdrawn",)]
    assert both.exit_code == 2


def test_two_lines_that_cancel_get_one_query(root: Path, tmp_path: Path) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE facts SET value = 220000 WHERE account = 'other_expenses'")

    [result] = run_new(run(root), "acme", tb.NAME, None)

    held = {x["account"]: x["query_id"] for x in result["lines"] if x["query_id"]}
    assert set(held) == {"revenue", "other_expenses"}
    assert len(set(held.values())) == 1


def test_a_shared_query_is_drafted_again_when_one_of_its_lines_changed(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)

    def expenses(value: int) -> dict[str, Any]:
        with connect(company_db_path(root, "acme"), write=True) as con:
            con.execute("UPDATE facts SET value = ? WHERE account = 'other_expenses'", [value])
        [result] = run_new(run(root), "acme", tb.NAME, None)
        return result

    [shared] = expenses(220000)["drafted"]
    assert expenses(220000)["kept"] == [shared]

    changed = expenses(230000)

    assert len(changed["drafted"]) == 2 and changed["kept"] == []
    assert changed["stale"] == [shared]


def test_no_draft_is_called_stale_while_a_ledger_is_unmapped(root: Path, tmp_path: Path) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    [first] = run_new(run(root), "acme", tb.NAME, None)
    [query_id] = first["drafted"]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE ledger_accounts SET status = 'pending', account = NULL, statement = NULL, "
            "side = NULL WHERE ledger = 'GST Payable'"
        )

    [again] = run_new(run(root), "acme", tb.NAME, None)

    assert again["unmapped"] == ["GST Payable"]
    assert again["stale"] == []
    assert "stale queries" not in tb_queries.format_result(again)
    assert rows(root, "SELECT query_id, status FROM accountant_queries") == [(query_id, "draft")]


def test_g1_checks_the_trial_balance_and_reopens_when_it_changes(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    assert g1_lines(root) == [
        (False, "FY25: no loaded Ledger Vouchers (`fin ingest acme <file> --kind "
         "trial_balance|ledger_vouchers`)"),
        (False, "FY26-H1: no loaded trial balance or Ledger Vouchers (`fin ingest acme "
         "<file> --kind trial_balance|ledger_vouchers`)"),
        (False, "10 trial balance ledgers not mapped to an account (`fin map ledgers acme`, "
         "then the user confirms them): Axis Bank Current Account, "
         f"{VENDORS[0]}, GST Payable, {CUSTOMERS[1]}, {CUSTOMERS[0]} and 5 more"),
        (False, "FY25: tb_vs_statements has not run (`fin reconcile acme --period FY25`)"),
        (True, "FY26-H1: unaudited management accounts; checked against its Ledger "
         "Vouchers only (no audited statement)"),
    ]  # fmt: skip

    load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", list(VOUCHERS)[:-1]), "ledger_vouchers")
    map_all(root)
    run_new(run(root), "acme", tb.NAME, None)

    lines = g1_lines(root)
    assert lines[0] == (
        True,
        "FY25: trial balance and Ledger Vouchers loaded, every ledger in both",
    )
    assert lines[2:4] == [
        (True, "every trial balance ledger is mapped to an account"),
        (True, "FY25: trial balance reconciled to the statements; every difference at or above "
         "the threshold is in a query"),
    ]  # fmt: skip

    ids = [r["ledger_id"] for r in ledgers.list_ledgers(run(root), "acme") if r["ledger"] == "Rent"]
    ledgers.confirm(run(root), "acme", ids, "power_and_fuel", actor=USER)

    assert g1_lines(root)[3] == (
        False,
        "FY25: tb_vs_statements ran on data that has changed since (`fin reconcile acme "
        "--period FY25`)",
    )


def test_a_withdrawn_query_does_not_count_for_g1_and_changes_its_hash(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    [first] = run_new(run(root), "acme", tb.NAME, None)
    quiet = "FY25: trial balance reconciled to the statements; every difference at or above"

    def g1() -> tuple[list[str], str]:
        with connect(company_db_path(root, "acme")) as con:
            [gate, *_] = gates.evaluate(gates.context(con, root, "acme"))
        return [line["text"] for line in gate["checklist"]], gate["input_hash"]

    texts, before = g1()
    assert any(t.startswith(quiet) for t in texts)

    queries.set_status(run(root), "acme", first["drafted"], "withdrawn", note="not needed")

    texts, after = g1()
    assert not any(t.startswith(quiet) for t in texts)
    assert any("not in a query" in t for t in texts)
    assert after != before


def test_a_stub_loads_labelled_unaudited_and_is_not_reconciled(root: Path, tmp_path: Path) -> None:
    stub_period = "1-Apr-2025 to 30-Sep-2025"
    lines = load(
        root, write_trial_balance(tmp_path / "s.xlsx", period=stub_period), "trial_balance"
    )

    assert lines[0].endswith("; FY26-H1 is the stub: unaudited management accounts")
    assert rows(root, "SELECT period, basis FROM source_files") == [("FY26-H1", "unaudited")]
    map_all(root)
    figures = rows(
        root,
        "SELECT period, basis, account, value FROM stub_figures WHERE account IN "
        "('revenue', 'cash', 'trade_payables') ORDER BY account",
    )
    assert figures == [
        ("FY26-H1", "unaudited management accounts", "cash", Decimal("250000.00")),
        ("FY26-H1", "unaudited management accounts", "revenue", Decimal("900000.00")),
        ("FY26-H1", "unaudited management accounts", "trade_payables", Decimal("180000.00")),
    ]
    run_root = run(root)
    with pytest.raises(ReconNotPossible, match="the stub has no audited statement"):
        run_new(run_root, "acme", tb.NAME, "FY26-H1")
    run_root = run(root)
    with pytest.raises(ReconCannotRun, match="tb_vs_statements has no period with its inputs"):
        run_new(run_root, "acme", tb.NAME, None)


def test_a_zero_on_one_side_only_is_never_matched(root: Path) -> None:
    accounts = load_accounts(root)
    stated = [("finance_cost", Decimal("0.00"), "stated #1")]
    nil = tb.Ledger(sheet="TB", row=9, name="Interest", net=Decimal("0.00"), account="finance_cost")

    def kind(found: list[tb.Ledger], figures: list[Any]) -> str:
        lines = tb.build_lines(accounts, "tb.xlsx", found, figures)
        [line] = [line for line in lines if line["account"] == "finance_cost"]
        return str(line["kind"])

    assert kind([], stated) == "right_only"
    assert kind([nil], []) == "left_only"
    assert kind([nil], stated) == "matched"

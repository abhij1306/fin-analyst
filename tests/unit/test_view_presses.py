"""A press on the deal page (`fin.view.presses`, docs/ui.md): it carries a hash of the rows as the
user saw them, `fin view apply` refuses it when one changed since, and the hook names each row. The
ledgers of the page: least sure first, with their latest balance; a proposal can name a Tally
group."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import ActionInvalid, InvalidMapping
from fin.db.schema import ensure_database
from fin.diligence import ledgers
from fin.paths import audit_db_path
from fin.view import presses, sync, tabs
from fin.view.tabs import build
from tests.helpers import fin, query
from tests.tally_fixtures import CUSTOMERS, write_trial_balance
from tests.unit.recon_fixtures import load, make_template, run
from tests.unit.test_gate_guard import gate_guard

PRESS = "review-confirm-ledgers"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    load(root, write_trial_balance(root / "tb.xlsx"), "trial_balance")
    propose(root, {"ledger": "Rent", "account": "other_expenses", "confidence": 0.9})
    propose(root, {"ledger": "Salaries", "account": "employee_expense", "confidence": 0.4})
    return root


@pytest.fixture
def root(data_root: Path, template: Path) -> Path:
    shutil.copytree(template, data_root, dirs_exist_ok=True)
    ensure_database(audit_db_path(data_root), "audit")
    (data_root / "logs").mkdir(exist_ok=True)
    return data_root


def propose(root: Path, *proposals: dict[str, Any]) -> int:
    rows = [{"confidence": 0.8, "reason": "by name", **p} for p in proposals]
    return ledgers.propose(run(root), "acme", rows)


def ledger_rows(root: Path) -> list[dict[str, Any]]:
    folder = Path(sync.sync(root, "acme")["dir"])
    tabs = json.loads((folder / "deal.json").read_text(encoding="utf-8"))["tabs"]
    return [row for row, _ in presses.rows_of(tabs, PRESS).values()]


def press_of(rows: list[dict[str, Any]]) -> str:
    ids = ",".join(r["id"] for r in rows)
    return f"{PRESS}:{ids}@{presses.press_hash(r['hash'] for r in rows)}"


def statuses(root: Path) -> dict[str, str]:
    rows = ledgers.list_ledgers(run(root), "acme")
    return {r["ledger"]: r["status"] for r in rows if r["account"]}


def test_a_press_applies_what_the_page_showed(root: Path) -> None:
    result = fin("view", "apply", "acme", press_of(ledger_rows(root)))

    assert result.exit_code == 0, result.output
    assert "'Rent' confirmed as other_expenses" in result.stdout
    assert statuses(root) == {"Rent": "confirmed", "Salaries": "confirmed"}


def test_a_press_on_a_row_that_changed_since_is_refused_and_nothing_is_applied(root: Path) -> None:
    rows = ledger_rows(root)
    propose(root, {"ledger": "Rent", "account": "finance_cost"})

    result = fin("view", "apply", "acme", press_of(rows[:1]), press_of(rows))

    assert result.exit_code == 2
    assert "E008: changed since it was pressed" in result.stderr
    assert statuses(root) == {"Rent": "proposed", "Salaries": "proposed"}


def test_the_hook_names_the_rows_beside_a_word_that_is_no_press(root: Path) -> None:
    text = press_of(ledger_rows(root))

    said = presses.described(root, "acme", [text, "2>"])

    assert said[:-1] == presses.described(root, "acme", [text])
    assert "'2>' is not a press of the deal page" in said[-1]


def test_the_hook_names_the_rows_of_a_press_inside_a_shell(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    command = f"uv run fin view apply acme {press_of(ledger_rows(root))}"

    hook = gate_guard()
    assert "Tally ledgers" in hook.pressed(command)
    assert hook.pressed(f"bash -c '{command}'") == hook.pressed(command)


def test_the_hook_names_each_row_of_a_press_or_says_it_changed(root: Path) -> None:
    rows = ledger_rows(root)
    text = press_of(rows)

    said = presses.described(root, "acme", [text, f"{PRESS}:1@000000000000"])

    assert said[0] == f"{PRESS}: 2 in Tally ledgers"
    assert re.match(r"  Salaries \| .*employee_expense \| 0\.4", said[1])
    assert said[-1].endswith("changed since it was pressed, fin will refuse it")


@pytest.mark.parametrize(
    ("item", "ids"), [("4", ["4"]), ("1-3,9", ["1", "2", "3", "9"]), ("g2", ["G2"])]
)
def test_a_press_names_runs_of_ids(item: str, ids: list[str]) -> None:
    press = presses.read(f"x:{item}@0123456789ab:why: this")
    assert (press.items, press.reason) == (ids, "why: this")


@pytest.mark.parametrize("press", ["x:1", "x:1@12", "x:9-1@0123456789ab", "x:1-9999@0123456789ab"])
def test_a_press_without_its_hash_or_with_bad_ids_is_e008(press: str) -> None:
    with pytest.raises(ActionInvalid):
        presses.read(press)


def test_ledgers_are_shown_least_sure_first_with_their_latest_balance(root: Path) -> None:
    rows = ledger_rows(root)
    [(balance,)] = [
        tuple(r.values())
        for r in query(
            root,
            "SELECT closing_debit - closing_credit AS b FROM trial_balance_current "
            "WHERE ledger = 'Salaries'",
        )
    ]
    assert [r["cells"][0] for r in rows] == ["Salaries", "Rent"]
    assert rows[0]["cells"][2] == f"{balance:,.2f} Dr"


def test_a_proposal_for_a_group_takes_its_waiting_ledgers_but_those_named(root: Path) -> None:
    group = "Sundry Debtors"
    stored = propose(
        root,
        {"group": group, "account": "trade_receivables"},
        {"ledger": CUSTOMERS[0], "account": "other_current_assets"},
    )

    accounts = {r["ledger"]: r["account"] for r in ledgers.list_ledgers(run(root), "acme")}
    assert stored == len(CUSTOMERS)
    assert accounts[CUSTOMERS[0]] == "other_current_assets"
    assert accounts[CUSTOMERS[1]] == "trade_receivables"
    with pytest.raises(InvalidMapping, match="no ledger of the group"):
        propose(root, {"group": "No Such Group", "account": "revenue"})


def test_map_ledgers_lists_what_waits_by_group(root: Path) -> None:
    shown = fin("map", "ledgers", "acme").stdout

    assert f"Sundry Debtors ({len(CUSTOMERS)}): {CUSTOMERS[0]}" in shown
    assert "Rent" not in shown
    assert "2 proposed, waiting for the user" in shown


def test_a_difference_names_its_reconciliation_line_and_sides(root: Path) -> None:
    assert fin("reconcile", "acme", "tb_vs_statements", "--period", "FY25").exit_code == 0

    [grid] = build(root, "acme", ["differences"])["differences"]["grids"]

    assert grid["heads"][:4] == ["Reconciliation", "Period", "Line", "Kind"]
    first = grid["rows"][0]
    assert all(first["cells"][:4])
    assert first["cells"][0] == "tb vs statements"
    assert [d["text"].split(":")[0] for d in first["detail"][:2]] == ["trial balance", "statements"]


def test_the_bridge_tab_starts_with_the_adjustments_and_their_view(root: Path) -> None:
    grids = build(root, "acme", ["bridge"])["bridge"]["grids"]

    assert grids[0]["title"].startswith("Adjustments")
    assert "View" in grids[0]["heads"]
    [adjusted] = [g for g in grids if g["title"].startswith("Adjusted P&L")]
    assert adjusted["rows"][-1]["cells"][0] == "EBITDA"


def test_a_long_differences_list_is_counted_and_cut_to_the_largest(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert fin("reconcile", "acme", "tb_vs_statements", "--period", "FY25").exit_code == 0
    [every] = build(root, "acme", ["differences"])["differences"]["grids"]
    monkeypatch.setattr(tabs, "DIFFERENCES", 1)

    counted, cut = build(root, "acme", ["differences"])["differences"]["grids"]

    assert cut["rows"] == every["rows"][:1]
    assert cut["note"].startswith(f"showing 1 of {len(every['rows'])}: the largest 1 of each")
    assert sum(int(r["cells"][4]) for r in counted["rows"]) == len(every["rows"])

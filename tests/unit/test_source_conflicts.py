"""Two loaded documents of the same standing that disagree (rule source_conflict, owner decision
11): the more conservative figure is used and named, an account's side comes from the dictionary,
the user's choice overrides it with their words, and the refusals E878."""

import shutil
from pathlib import Path

import pytest

from fin.audit.errors import SourceChoiceRefused
from fin.audit.logger import Run
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.map.dictionary import Account, sides
from fin.paths import audit_db_path, company_db_path
from fin.source_conflicts import format_case, list_conflicts, use_document

FIGURES = {1: 100, 2: 120}


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("conflicts") / "data"
    root.mkdir()
    write_default_config(root)
    ensure_database(audit_db_path(root), "audit")
    ensure_database(company_db_path(root, "acme"), "company")
    with connect(company_db_path(root, "acme"), write=True) as con:
        for doc_id, value in FIGURES.items():
            con.execute(
                "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
                "status, archive_path, run_id, ingested_at, period_end, basis, basis_source) "
                "VALUES (?, ?, ?, 1, 'FY24', 'standalone', 'loaded', 'x', 'r', now(), "
                "DATE '2024-03-31', 'provisional', 'set by the user')",
                [doc_id, f"mis{doc_id}.xlsx", f"sha{doc_id}"],
            )
            con.execute(
                "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, "
                "raw_label, raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (?, ?, "
                "'PL', 'C5', 'profit_and_loss', '', 'Revenue', '', '', 1, 'r')",
                [doc_id, doc_id],
            )
            con.execute(
                "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, "
                "value, confirmed, run_id, period, period_months) VALUES (?, ?, 'revenue', "
                "'FY24', DATE '2024-03-31', 'standalone', ?, true, 'r', 'FY24', 12)",
                [doc_id, doc_id, value],
            )
        con.execute(
            "INSERT INTO findings (finding_id, doc_id, file_name, check_name, finding, status, "
            "label, period, scope, run_id, recorded_at, status_run_id, status_at) VALUES (7, 2, "
            "'mis2.xlsx', 'cross_document', 'differs', 'open', 'revenue', 'FY24', 'standalone', "
            "'r', now(), 'r', now())"
        )
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("fin.source_conflicts.refresh_analytics", lambda run, companies: None)
    return Path(shutil.copytree(template, tmp_path / "data"))


def current(root: Path) -> list[tuple]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(
            "SELECT doc_id, CAST(value AS INTEGER) FROM current_facts WHERE account = 'revenue'"
        ).fetchall()


def test_the_conservative_figure_is_used_and_named(root: Path) -> None:
    assert current(root) == [(1, 100)]
    [case] = list_conflicts(root, "acme")["cases"]
    assert case["finding_id"] == 7
    assert case["reason"] == "lower of two provisional documents: fin's default"
    assert [(d["doc_id"], d["used"]) for d in case["documents"]] == [(1, True), (2, False)]
    assert format_case(case)[1].startswith("  * document 1 mis1.xlsx (provisional)")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("INSERT INTO account_sides VALUES ('revenue', 'higher')")
    assert current(root) == [(2, 120)]


def test_the_users_choice_overrides_it_with_their_words(root: Path) -> None:
    case = use_document(Run("test", {}, root), "acme", 7, 2, "use the later MIS", actor="user")
    assert current(root) == [(2, 120)]
    assert case["reason"] == 'the user\'s choice (the user): "use the later MIS"'
    case = use_document(Run("test", {}, root), "acme", 7, 1, "back to the first", actor="user")
    assert current(root) == [(1, 100)]
    with connect(company_db_path(root, "acme")) as con:
        statuses = con.execute("SELECT status FROM source_choices ORDER BY choice_id").fetchall()
    assert statuses == [("replaced",), ("in_force",)]


@pytest.mark.parametrize(("finding_id", "doc_id", "words"), [(7, 3, "x"), (8, 1, "x"), (7, 1, " ")])
def test_refusals(root: Path, finding_id: int, doc_id: int, words: str) -> None:
    with pytest.raises(SourceChoiceRefused) as err:
        use_document(Run("test", {}, root), "acme", finding_id, doc_id, words, actor="user")
    assert err.value.code == "E878"


def test_sides_from_the_dictionary() -> None:
    accounts = {
        "total_assets": Account("balance_sheet", None, None),
        "cash": Account("balance_sheet", "total_assets", 1),
        "total_equity_and_liabilities": Account("balance_sheet", None, None),
        "total_equity": Account("balance_sheet", "total_equity_and_liabilities", 1),
        "share_capital": Account("balance_sheet", "total_equity", 1),
        "borrowings": Account("balance_sheet", "total_equity_and_liabilities", 1),
        "profit": Account("profit_and_loss", None, None),
        "revenue": Account("profit_and_loss", "profit", 1),
        "expenses": Account("profit_and_loss", "profit", -1),
        "rent": Account("profit_and_loss", "expenses", 1),
        "cf_capex": Account("cash_flow", "cfi", 1),
    }
    assert sides(accounts) == {
        "total_assets": "lower",
        "cash": "lower",
        "total_equity_and_liabilities": "higher",
        "total_equity": "lower",
        "share_capital": "lower",
        "borrowings": "higher",
        "profit": "lower",
        "revenue": "lower",
        "expenses": "higher",
        "rent": "higher",
        "cf_capex": "lower",
    }

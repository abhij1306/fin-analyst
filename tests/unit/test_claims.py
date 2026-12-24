"""Management figures against the books (SPEC-22 item 2): each verdict, a missing books figure, the
conservative pick named, the query draft on topic mis_kpi, and the refusals E875 and E876."""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fin.audit.errors import ClaimRefused, ClaimUnknown
from fin.claims import store
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, company_db_path
from fin.playbook import Resolved
from tests.helpers import run

REVENUE = {"FY24": 9000000, "FY25": 10000000}
FILE = ("fsFY25.xlsx", "KPI!C4", None)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from fin.config import write_default_config

    root = tmp_path_factory.mktemp("claims") / "data"
    root.mkdir()
    write_default_config(root)
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    ensure_database(audit_db_path(root), "audit")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 'open', 'r0', ?)",
            [utcnow()],
        )
        for doc_id, (period, value) in enumerate(REVENUE.items(), start=1):
            con.execute(
                "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
                "status, archive_path, run_id, ingested_at, basis) VALUES (?, ?, ?, 1, ?, "
                "'standalone', 'loaded', 'x', 'r0', now(), 'audited')",
                [doc_id, f"fs{period}.xlsx", f"s{doc_id}", period],
            )
            con.execute(
                "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, "
                "raw_label, raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (?, ?, "
                "'PL', 'C3', 'profit_and_loss', '', 'Revenue', '', '', 1, 'r0')",
                [doc_id, doc_id],
            )
            con.execute(
                "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, "
                "value, confirmed, run_id, period, period_months) VALUES (?, ?, 'revenue', ?, "
                "?, 'standalone', ?, true, 'r0', ?, 12)",
                [doc_id, doc_id, period, f"20{period[2:]}-03-31", value, period],
            )
    return root


def add(root: Path, measure: str, period: str, value: str, source=FILE) -> dict:
    return store.add(
        run(root),
        "acme",
        measure=measure,
        period=period,
        value=value,
        source=source,
        actor="ai:claude",
    )


@pytest.fixture(scope="module")
def added(template: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    """One copy with a claim of each verdict, added once (each add reads the books)."""
    root = Path(shutil.copytree(template, tmp_path_factory.mktemp("added") / "data"))
    claims = {
        "ties": add(root, "revenue", "FY25", "10050000"),
        "lower": add(root, "revenue", "FY24", "9500000"),
        "higher": add(root, "revenue", "FY25", "9700000"),
        "missing": add(root, "net_retention", "FY24", "1.0", (None, None, "about 100%, the CFO")),
    }
    return root, claims


def test_each_verdict_and_a_missing_books_figure(added: tuple[Path, dict]) -> None:
    root, claims = added
    assert claims["ties"]["verdict"] == "ties"
    assert claims["ties"]["used_value"] == Decimal(10000000)
    assert claims["lower"]["verdict"] == "books_lower"
    assert claims["lower"]["difference"] == Decimal(-500000)
    assert claims["higher"]["verdict"] == "books_higher"
    assert claims["missing"]["verdict"] == "no_books_figure"
    assert claims["missing"]["used_value"] is None
    assert claims["missing"]["claim_source"] == "the user's words: about 100%, the CFO"
    with connect(company_db_path(root, "acme")) as con:
        plain = con.execute(
            "SELECT verdict FROM claims_vs_books() WHERE claim_id = ?",
            [claims["lower"]["claim_id"]],
        ).fetchone()
    assert plain == ("books_lower",)


def test_plain_sql_reads_the_close_rule_the_cli_reads(root: Path) -> None:
    claim = add(root, "revenue", "FY24", "9500000")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE rule_values SET value = '0.06' WHERE rule = 'claim_close_pct'")
        close = con.execute(
            "SELECT verdict FROM claims_vs_books() WHERE claim_id = ?", [claim["claim_id"]]
        ).fetchone()
    assert close == ("close",)


def test_the_conservative_pick_is_named(added: tuple[Path, dict]) -> None:
    lower, higher = added[1]["lower"], added[1]["higher"]
    assert lower["used_value"] == Decimal(9000000)
    assert lower["used_reason"].startswith("the books, the lower of the two")
    assert "source_conflict = conservative, fin's default" in lower["used_reason"]
    assert higher["used_value"] == Decimal(9700000)
    assert higher["used_reason"].startswith("the management figure, the lower")
    ask = Resolved(
        "source_conflict", "ask", "P-001", "playbook P-001, the user's words, 2026-11-30"
    )
    held = f"held for the user (source_conflict = ask, {ask.source})"
    assert store.used(lower, ask) == (None, held)


def test_capex_takes_the_higher_figure(root: Path) -> None:
    """The figure the books use and the side the reason names agree: capex is the higher."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (3, 2, 'CF', 'C9', "
            "'cash_flow', '', 'Purchase of fixed assets', '', '', 1, 'r0')"
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (3, 2, 'cf_capex', 'FY25', "
            "DATE '2025-03-31', 'standalone', -500000, true, 'r0', 'FY25', 12)"
        )
    row = add(root, "capex", "FY25", "400000")
    assert row["verdict"] == "books_higher"
    assert row["used_value"] == Decimal(500000)
    assert row["used_reason"].startswith("the books, the higher of the two")


def test_the_query_draft_carries_both_figures(added: tuple[Path, dict]) -> None:
    root, claims = added
    claim_id = claims["lower"]["claim_id"]
    query = store.query(run(root), "acme", claim_id, "Why does the MIS revenue differ?")
    assert query["topic"] == "mis_kpi"
    assert query["status"] == "draft"
    assert query["amount"] == Decimal(500000)
    assert query["sources"] == (
        "management figure ₹9,500,000.00: fsFY25.xlsx KPI!C4; books ₹9,000,000.00: metric revenue"
    )
    fin_run = run(root)
    with pytest.raises(ClaimUnknown):
        store.query(fin_run, "acme", claim_id, "Again?")
    [row] = store.compare(root, "acme", claim_id=claim_id)["claims"]
    assert (row["query_id"], row["query_status"]) == (query["query_id"], "draft")


def test_drop_and_unknown_ids(added: tuple[Path, dict]) -> None:
    root, claims = added
    claim_id = claims["ties"]["claim_id"]
    assert store.drop(run(root), "acme", claim_id)["status"] == "dropped"
    fin_run = run(root)
    with pytest.raises(ClaimUnknown) as err:
        store.drop(fin_run, "acme", claim_id)
    assert err.value.code == "E876"


@pytest.mark.parametrize(
    ("measure", "period", "value", "source"),
    [
        ("bookings", "FY25", "1", FILE),
        ("revenue", "FY22", "1", FILE),
        ("revenue", "FY25", "about ten", FILE),
        ("revenue", "FY25", "1", (None, None, None)),
        ("revenue", "FY25", "1", ("mis.xlsx", None, None)),
        ("top5_share", "FY25", "42", FILE),
        ("revenue", "FY25", "0.21", FILE),
        ("customer_count", "FY25", "12.5", FILE),
        ("revenue_by_product_line", "FY25", "1", FILE),
    ],
)
def test_refusals(root: Path, measure: str, period: str, value: str, source: tuple) -> None:
    with pytest.raises(ClaimRefused) as err:
        add(root, measure, period, value, source)
    assert err.value.code == "E875"


def test_a_document_fin_has_not_seen_is_refused(root: Path) -> None:
    with pytest.raises(ClaimRefused, match="neither a file loaded"):
        add(root, "revenue", "FY25", "10000000", ("nowhere.xlsx", "KPI!C4", None))


def test_a_group_figure_needs_its_scope(root: Path) -> None:
    group = (None, None, "The group's revenue is 1 crore, the CFO")
    with pytest.raises(ClaimRefused, match="--scope consolidated"):
        add(root, "revenue", "FY25", "10000000", (None, None, "Groups revenue of 1 crore"))
    with pytest.raises(ClaimRefused, match="--scope consolidated"):
        add(root, "revenue", "FY25", "10000000", group)

    stated = store.add(run(root), "acme", measure="revenue", period="FY25", value="10000000",
                       source=group, scope="consolidated", actor="ai:claude")  # fmt: skip
    assert stated["scope"] == "consolidated"

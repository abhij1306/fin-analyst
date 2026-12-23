"""Gates (fin.diligence.gates) on a small company database: checklists, approval in order, and a
gate reopening when the data under it changes."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.audit.errors import GateNotApproved, GateNotReady
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import open_items
from fin.diligence.gates import NAMES, Context, approve_in, evaluate, require
from fin.reconcile.checks import NOTHING


@pytest.fixture
def con(tmp_path: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    """Engagement #1 on FY24,FY25 with one loaded document (FY24 figures) and one held one."""
    path = tmp_path / "acme.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 'open', 'r0', now())"
        )
        add_document(con, 1, "a.xlsx", "loaded", "FY24")
        add_document(con, 2, "b.xlsx", "held", "FY25")
        yield con


def add_document(
    con: duckdb.DuckDBPyConnection, doc_id: int, name: str, status: str, period: str
) -> None:
    con.execute(
        "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, status, "
        "archive_path, run_id, ingested_at) VALUES (?, ?, ?, 1, ?, 'standalone', ?, 'x', 'r0', "
        "now())",
        [doc_id, name, f"sha-{doc_id}", period, status],
    )
    con.execute(
        "INSERT INTO raw_values (raw_id, doc_id, statement, section, raw_label, raw_value_text, "
        "raw_unit, rupees_per_unit, run_id) VALUES (?, ?, 'profit_and_loss', '', 'Revenue', '1', "
        "'', 1, 'r0')",
        [doc_id, doc_id],
    )
    con.execute(
        "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
        "confirmed, run_id, period, period_months) VALUES (?, ?, 'revenue', ?, "
        "DATE '2024-03-31', 'standalone', 1, true, 'r0', ?, 12)",
        [doc_id, doc_id, period, period],
    )


def raise_draft(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "INSERT INTO accountant_queries (engagement_id, origin, question, sources, status, "
        "created_run_id, created_at, status_run_id, status_at) "
        "VALUES (1, 'manual', 'Why?', 'a.xlsx P&L!C7', 'draft', 'r0', now(), 'r0', now())"
    )


def ctx(con: duckdb.DuckDBPyConnection, pending: list[dict[str, Any]] | None = None) -> Context:
    [engagement] = [
        dict(zip(("engagement_id", "periods"), row, strict=True))
        for row in con.execute("SELECT engagement_id, periods FROM engagement").fetchall()
    ]
    return Context(con, "acme", engagement, pending or [])


def states(context: Context) -> list[tuple[str, str, str | None]]:
    return [(g["gate"], g["state"], g["reason"]) for g in evaluate(context)]


def test_an_approval_returns_the_gate_as_evaluated_after_it(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")

    approved = approve_in(run, ctx(con), "G1")

    assert approved["state"] == "approved"
    assert approved["reason"] is None
    assert approved == evaluate(ctx(con))[0]


def test_g1_checklist_names_what_is_missing(con: duckdb.DuckDBPyConnection) -> None:
    pending = [{"id": 3, "status": "pending", "statement": "x", "section": "", "label": "Misc"}]

    [g1, g2, g3] = evaluate(ctx(con, pending))

    assert [(line["ok"], line["text"]) for line in g1["checklist"]] == [
        (True, "FY24: a loaded document has mapped figures for it"),
        (False, "FY25: no loaded document has mapped figures for it"),
        (False, "held documents: doc_id 2 b.xlsx (`fin findings list acme`)"),
        (False, "1 mapping items waiting for review (`fin review list acme`)"),
        (True, "no figures stated by the user"),
        (True, "no figures corrected after fin read them"),
        (True, "no trial balance loaded and no stub: the trial balance checks apply once one is"),
    ]
    assert [(line["ok"], line["text"]) for line in g2["checklist"]] == [
        (True, "no queries in draft"),
        (True, NOTHING),
    ]
    assert [(line["ok"], line["text"]) for line in g3["checklist"]] == [
        (True, "no sales register loaded: nothing to recast")
    ]
    assert states(ctx(con)) == [
        ("G1", "open", None),
        ("G2", "open", None),
        ("G3", "open", None),
    ]


def test_gates_are_approved_in_order_and_only_when_the_checklist_passes(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    run = Run("gate approve", {}, tmp_path)

    gate_ctx = ctx(con)
    with pytest.raises(GateNotReady) as early:
        approve_in(run, gate_ctx, "G2")
    with pytest.raises(GateNotReady) as failing:
        approve_in(run, gate_ctx, "G1")

    assert str(early.value) == (
        "E802: gate G2 (Reconciliation) of acme cannot be approved"
        " before gate G1 (Ingestion), which is "
        "open; nothing approved. See `fin gate status acme`"
    )
    assert str(failing.value) == (
        "E802: gate G1 (Ingestion) of acme cannot be approved"
        "; its checklist fails: FY25: no loaded "
        "document has mapped figures for it; held documents: doc_id 2 b.xlsx (`fin findings list "
        "acme`). Nothing approved"
    )
    assert con.execute("SELECT count(*) FROM gate_approvals").fetchall() == [(0,)]

    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    assert approve_in(run, ctx(con), "G1")["state"] == "approved"
    assert approve_in(run, ctx(con), "G2")["state"] == "approved"

    assert states(ctx(con)) == [
        ("G1", "approved", None),
        ("G2", "approved", None),
        ("G3", "open", None),
    ]
    assert con.execute("SELECT engagement_id, gate FROM gate_approvals").fetchall() == [
        (1, "G1"),
        (1, "G2"),
    ]


def test_a_gate_reopens_when_its_data_changes(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    for name in ("G1", "G2", "G3"):
        approve_in(run, ctx(con), name)
    require(ctx(con), "G3", "fin engagement close")

    raise_draft(con)

    assert states(ctx(con)) == [
        ("G1", "approved", None),
        ("G2", "reopened", "changed since it was approved: queries"),
        ("G3", "reopened", "G2 is not approved"),
    ]
    gate_ctx = ctx(con)
    with pytest.raises(GateNotApproved) as refused:
        require(gate_ctx, "G2", "fin adjust accept")
    assert str(refused.value) == (
        "E801: `fin adjust accept` needs gate G2 (Reconciliation) approved"
        "; it is reopened (changed "
        "since it was approved: queries). Nothing changed. See `fin gate status acme`"
    )
    with pytest.raises(GateNotApproved) as close:
        require(gate_ctx, "G3", "fin engagement close")
    assert str(close.value) == (
        "E801: `fin engagement close` needs gate G3 (Recast) approved"
        "; gate G2 (Reconciliation) "
        "before it is reopened (changed since it was approved: queries). Nothing changed. See "
        "`fin gate status acme`"
    )

    add_document(con, 3, "c.xlsx", "loaded", "FY25")

    assert states(ctx(con))[0] == ("G1", "reopened", "changed since it was approved: documents")


def test_there_is_no_adjustments_gate_and_fdd_proposals_are_open_items_that_reopen_nothing(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """Owner decision 1 (2026-11-30): G4 is gone; what it checked is the open items list."""
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    for name in ("G1", "G2", "G3"):
        approve_in(run, ctx(con), name)

    con.execute(
        "INSERT INTO netdebt_items (engagement_id, period, amount, description, evidence, status, "
        "created_run_id, created_at, status_run_id, status_at) VALUES (1, 'FY25', 5000, "
        "'Gratuity shortfall', 'fin provisions show', 'proposed', 'r0', now(), 'r0', now())"
    )
    con.execute(
        "INSERT INTO tax_ledgers (ledger, status, tax_class, reason, run_id, changed_at) "
        "VALUES ('GST Output', 'proposed', 'gst_output', 'name', 'r0', now())"
    )

    assert NAMES == ("G1", "G2", "G3")
    assert [state for _, state, _ in states(ctx(con))] == ["approved"] * 3
    require(ctx(con), "G3", "fin engagement close")
    assert open_items.items(con, "acme", 1) == [
        "proposed net debt items: #1 (the user decides them: `fin netdebt item list acme`)",
        "proposed tax classes: #1 (the user decides them: `fin review list acme --tax`)",
    ]


def test_g1_counts_only_mapped_figures_and_an_approved_gate_whose_checklist_fails_reopens(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    con.execute("UPDATE facts SET account = NULL, confirmed = false WHERE doc_id = 2")
    [g1, *_] = evaluate(ctx(con))
    assert g1["checklist"][1] == {
        "ok": False,
        "text": "FY25: no loaded document has mapped figures for it",
    }
    con.execute(
        "INSERT INTO gate_approvals (engagement_id, gate, input_hash, input_hashes, checklist, "
        "approved_run_id, approved_at) VALUES (1, 'G1', ?, ?, '[]', 'r0', now())",
        [g1["input_hash"], json.dumps(g1["input_hashes"])],
    )

    assert states(ctx(con))[0] == ("G1", "reopened", "its checklist fails now")
    the_ctx = ctx(con)
    with pytest.raises(GateNotApproved):
        require(the_ctx, "G1", "fin gate approve G2")


def test_g1_reopens_when_a_figure_changes(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    con.execute("UPDATE facts SET account = 'revenue'")
    approve_in(run, ctx(con), "G1")
    approve_in(run, ctx(con), "G2")

    con.execute("UPDATE facts SET value = 2 WHERE doc_id = 1")

    assert states(ctx(con)) == [
        ("G1", "reopened", "changed since it was approved: figures"),
        ("G2", "reopened", "G1 is not approved"),
        ("G3", "open", None),
    ]


def state_figure(con: duckdb.DuckDBPyConnection, period: str) -> None:
    con.execute(
        "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
        "scope, value, reason, actor, status, run_id, stated_at) VALUES ('finance_cost', ?, ?, 12, "
        "DATE '2024-03-31', 'standalone', 0, 'no line', 'user', 'stated', 'r1', now())",
        [period, period],
    )


def test_g1_reopens_when_the_user_states_a_figure(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    approve_in(run, ctx(con), "G1")

    state_figure(con, "FY24")

    assert states(ctx(con))[0] == (
        "G1",
        "reopened",
        "changed since it was approved: figures, stated figures",
    )


def test_g1_needs_a_loaded_document_for_a_period_a_stated_figure_alone_does_not_cover(
    con: duckdb.DuckDBPyConnection,
) -> None:
    con.execute("DELETE FROM documents WHERE doc_id = 2")
    state_figure(con, "FY25")

    [gate] = [g for g in evaluate(ctx(con)) if g["gate"] == "G1"]

    assert [(line["ok"], line["text"]) for line in gate["checklist"]][:2] == [
        (True, "FY24: a loaded document has mapped figures for it"),
        (False, "FY25: no loaded document has mapped figures for it"),
    ]
    assert (True, "figures stated by the user, not from a document: #1 finance_cost FY25 "
            "standalone 0.00: no line (`fin fact list acme`)") in [
        (line["ok"], line["text"]) for line in gate["checklist"]
    ]  # fmt: skip


def test_g2_stays_approved_as_an_approved_query_moves_on_and_reopens_when_reworded(
    con: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    run = Run("gate approve", {}, tmp_path)
    con.execute("UPDATE documents SET status = 'loaded' WHERE doc_id = 2")
    raise_draft(con)
    con.execute("UPDATE accountant_queries SET status = 'approved'")
    approve_in(run, ctx(con), "G1")
    approve_in(run, ctx(con), "G2")

    for status in ("sent", "answered", "closed"):
        con.execute("UPDATE accountant_queries SET status = ?", [status])
        assert states(ctx(con))[1] == ("G2", "approved", None)

    con.execute("UPDATE accountant_queries SET question = 'Why, exactly?'")

    assert states(ctx(con))[1] == ("G2", "reopened", "changed since it was approved: queries")

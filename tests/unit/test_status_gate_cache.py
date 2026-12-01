"""UI-6: `fin status` and the menu counts read the gate states from a cache kept per data version,
so a request with no write since the last one does not evaluate the gates (nor every reconciliation
input hash under them) again; a write through fin, or a mapping item changing, does."""

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

import fin.status
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.diligence import gates as gate_module
from fin.diligence.gates import approve
from fin.paths import company_db_path, review_dir
from fin.status import company_status
from tests.diligence_ui_fixtures import build_root
from tests.engagement_root import engagement_root


@pytest.fixture
def evaluated(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    real = fin.status.states

    def counting(ctx: Any) -> dict[str, str]:
        calls.append(ctx.company)
        return real(ctx)

    monkeypatch.setattr(fin.status, "states", counting)
    return calls


def gates(root: Path) -> dict[str, str]:
    return company_status(Run("status", {}, root), "acme")["diligence"]["gates"]


def approve_g1(root: Path) -> None:
    approve(Run("gate approve", {}, root), "acme", "G1")


def test_the_gates_are_evaluated_once_until_a_write(tmp_path: Path, evaluated: list[str]) -> None:
    root = engagement_root(tmp_path)
    first = [gates(root) for _ in range(3)]
    assert len(evaluated) == 1
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO accountant_queries (engagement_id, origin, status, question, sources, "
            "amount, period, created_run_id, created_at, status_run_id, status_at) VALUES "
            "(1, 'manual', 'draft', 'Why?', 'a.xlsx', 500000, 'FY25', 'r', ?, 'r', ?)",
            [utcnow(), utcnow()],
        )
    after_write = gates(root)
    assert len(evaluated) == 2
    assert first == [dict.fromkeys(("G1", "G2", "G3"), "open")] * 3
    assert after_write == dict.fromkeys(("G1", "G2", "G3"), "open")


def test_a_cached_state_follows_an_approval_and_a_changed_mapping_item(
    tmp_path: Path, evaluated: list[str]
) -> None:
    root = build_root(tmp_path)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    assert gates(root)["G1"] == "open"
    approve_g1(root)
    assert gates(root)["G1"] == "approved"
    item = {"id": 1, "status": "proposed", "statement": "balance_sheet", "section": "",
            "label": "Debtors", "facts": 0, "where": [], "account": "trade_receivables",
            "confidence": 0.9, "reason": "by name"}  # fmt: skip
    folder = review_dir(root, "acme")
    folder.mkdir(parents=True)
    pending = {"company": "acme", "next_id": 2, "items": [item]}
    (folder / "pending.json").write_text(json.dumps(pending), encoding="utf-8")
    assert gates(root)["G1"] == "reopened"
    assert gates(root)["G1"] == "reopened"
    assert len(evaluated) == 3


def test_the_states_work_out_the_inputs_of_an_approved_gate_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tab counts need each gate's state only: an open gate's inputs and checklist (every
    reconciliation hashed again) are not worked out; an approved one's are, to tell if it
    reopened."""
    root = build_root(tmp_path)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    worked: list[str] = []

    def counted(gate: Any) -> Any:
        def inputs(ctx: Any) -> dict[str, Any]:
            worked.append(gate.name)
            return gate.inputs(ctx)

        return dataclasses.replace(gate, inputs=inputs)

    monkeypatch.setattr(gate_module, "GATES", tuple(counted(g) for g in gate_module.GATES))
    assert gates(root) == dict.fromkeys(("G1", "G2", "G3"), "open")
    assert worked == []
    approve_g1(root)
    worked.clear()
    assert gates(root)["G1"] == "approved"
    assert worked == ["G1"]


def test_the_engagement_screen_shows_the_states_evaluate_gives(tmp_path: Path) -> None:
    """The Engagement screen's gate grid reads `gate_states`: the same gate, title and state as
    the full evaluation, open, approved and reopened alike."""
    root = build_root(tmp_path)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    run = Run("status", {}, root)

    def both() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        full = gate_module.gate_status(run, "acme")["gates"]
        shown = [{"gate": g["gate"], "title": g["title"], "state": g["state"]} for g in full]
        return gate_module.gate_states(run, "acme"), shown

    found, expected = both()
    assert found == expected
    approve_g1(root)
    found, expected = both()
    assert found == expected
    assert found[0]["state"] == "approved"
    folder = review_dir(root, "acme")
    folder.mkdir(parents=True)
    item = {"id": 1, "status": "proposed", "statement": "balance_sheet", "section": "",
            "label": "Debtors", "facts": 0, "where": [], "account": "trade_receivables",
            "confidence": 0.9, "reason": "by name"}  # fmt: skip
    pending = {"company": "acme", "next_id": 2, "items": [item]}
    (folder / "pending.json").write_text(json.dumps(pending), encoding="utf-8")
    found, expected = both()
    assert found == expected
    assert found[0]["state"] == "reopened"

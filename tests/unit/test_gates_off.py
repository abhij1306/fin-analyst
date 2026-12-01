"""config.toml [diligence] gates = "off" (owner, 2026-11-29): a test data folder passes the gates
without stopping, every gate surface says so, nothing is approved by it, and the default is on."""

from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import DependencyVersionMismatch, GateNotApproved
from fin.audit.logger import Run
from fin.config import config_path, load_config
from fin.db.conn import connect
from fin.diligence import adjustments, engagement, gates
from fin.doctor import GATES_OFF_FIX, check_config
from fin.evals.bundle import _doctor, format_bundle
from fin.paths import company_db_path
from fin.report.dd_tables import gates_table
from fin.services.diligence import close_engagement
from fin.status import format_status, status
from fin.wording import gates_off
from tests.engagement_root import engagement_root

LINE = "The gates are off for this data folder by a test setting"


def run(root: Path) -> Run:
    return Run("test", {}, root)


def set_gates(root: Path, value: str | None) -> None:
    """Write [diligence] gates = value (None: drop the line)."""
    path = config_path(root)
    lines = [x for x in path.read_text(encoding="utf-8").splitlines() if not x.startswith("gates")]
    at = lines.index("invoice_due_days = 90") + 1
    if value is not None:
        lines.insert(at, f"gates = {value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def sql(root: Path, text: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme"), write=True) as con:
        return con.execute(text, args or []).fetchall()


def proposed_adjustment(root: Path) -> int:
    [(query_id,)] = sql(
        root,
        "INSERT INTO accountant_queries (engagement_id, origin, question, sources, status, "
        "created_run_id, created_at, status_run_id, status_at) VALUES (1, 'manual', 'Why?', "
        "'a.xlsx PL!C7', 'sent', 'r0', now(), 'r0', now()) RETURNING query_id",
    )
    [(adj_id,)] = sql(
        root,
        "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
        "revenue_effect, "
        "cost_effect, description, query_id, status, created_run_id, created_at, status_run_id, "
        "status_at) VALUES (1, 'FY25', 'standalone', 'normalisation', 'both', 10, 0, -10, "
        "'one-off', ?, "
        "'proposed', 'r0', now(), 'r0', now()) RETURNING adj_id",
        [query_id],
    )
    return int(adj_id)


def approvals(root: Path) -> int:
    return sql(root, "SELECT count(*) FROM gate_approvals")[0][0]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


@pytest.mark.parametrize("value", ['"on"', None])
def test_the_gates_are_on_by_default_and_e801_still_refuses(root: Path, value: str | None) -> None:
    set_gates(root, value)
    adj_id = proposed_adjustment(root)

    assert load_config(root).diligence_gates == "on"
    fin_run = run(root)
    with pytest.raises(GateNotApproved) as accept:
        adjustments.decide(fin_run, "acme", [adj_id], "accepted")
    fin_run = run(root)
    with pytest.raises(GateNotApproved) as close:
        engagement.close_engagement(fin_run, "acme")

    assert accept.value.code == close.value.code == "E801"
    assert sql(root, "SELECT status FROM adjustments") == [("proposed",)]
    assert sql(root, "SELECT status FROM engagement") == [("open",)]


def test_off_lets_accept_and_close_run_and_approves_nothing(root: Path) -> None:
    set_gates(root, '"off"')
    adj_id = proposed_adjustment(root)

    [accepted] = adjustments.decide(run(root), "acme", [adj_id], "accepted")
    closed = engagement.close_engagement(run(root), "acme")

    assert accepted["status"] == "accepted"
    assert closed["status"] == "closed"
    assert approvals(root) == 0


def test_turning_the_gates_back_on_refuses_again_with_nothing_approved(root: Path) -> None:
    set_gates(root, '"off"')
    adjustments.decide(run(root), "acme", [proposed_adjustment(root)], "accepted")
    set_gates(root, '"on"')
    second = proposed_adjustment(root)

    fin_run = run(root)
    with pytest.raises(GateNotApproved, match="E801"):
        adjustments.decide(fin_run, "acme", [second], "accepted")

    assert approvals(root) == 0
    states = [g["state"] for g in gates.gate_status(run(root), "acme")["gates"]]
    assert states == ["open", "open", "open"]


@pytest.mark.parametrize("value", ['"maybe"', "false", '"OFF"'])
def test_a_value_other_than_on_or_off_is_refused(root: Path, value: str) -> None:
    set_gates(root, value)

    with pytest.raises(DependencyVersionMismatch, match=r"diligence\.gates") as refused:
        load_config(root)

    assert refused.value.code == "E002"


def surfaces(root: Path) -> dict[str, str]:
    gate_result = gates.gate_status(run(root), "acme")
    engagement_result = engagement.engagement_status(run(root), "acme")
    data = {"gates": [], "gates_off": gates.off_note(root) and gates.off_note(root).screen}
    return {
        "gate status": gates.format_status(gate_result),
        "engagement status": engagement.format_status(engagement_result),
        "fin status": format_status(status(run(root), "acme")),
        "report": gates_table(data),
        "doctor": str(check_config(root).detail),
        "bundle": format_bundle({"fin_version": "x", "git_commit": None, "with_figures": False,
                                 "doctor": _doctor(root), "companies": []}),
    }  # fmt: skip


def test_off_shows_one_plain_line_on_every_surface_and_on_shows_none(root: Path) -> None:
    on = surfaces(root)
    set_gates(root, '"off"')
    off = surfaces(root)

    assert all(LINE not in text for text in on.values()), on
    assert all(LINE in text for text in off.values()), off
    assert gates_off() in off["gate status"].splitlines()
    config_check = check_config(root)
    assert config_check.ok
    assert config_check.warning
    assert config_check.fix == GATES_OFF_FIX


def test_the_gates_and_engagement_screens_show_the_line(root: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("jinja2")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from fin.ui.server import create_app

    client = TestClient(create_app(root, "t0ken", 8765), base_url="http://127.0.0.1:8765")
    client.get("/?token=t0ken")
    screens = ("gates", "engagement")
    assert all(LINE not in client.get(f"/partials/{s}?company=acme").text for s in screens)

    set_gates(root, '"off"')

    for screen in screens:
        text = client.get(f"/partials/{screen}?company=acme").text
        assert gates_off().screen.replace('"', "&#34;") in text, screen


def approved_query(root: Path) -> None:
    sql(
        root,
        "INSERT INTO accountant_queries (engagement_id, origin, question, sources, status, "
        "created_run_id, created_at, status_run_id, status_at) VALUES (1, 'manual', 'Why?', "
        "'a.xlsx PL!C7', 'approved', 'r0', now(), 'r0', now())",
    )


def test_off_is_said_by_close_and_by_the_query_export(root: Path) -> None:
    """DI-7: fin engagement close and the query export (Summary sheet, email) say the gates are off
    when they are, and nothing when they are on."""
    from openpyxl import load_workbook

    from fin.diligence.export import export_queries

    approved_query(root)
    on_book, on_mail = export_queries(run(root), "acme")
    set_gates(root, '"off"')
    off_book, off_mail = export_queries(run(root), "acme")
    closed = close_engagement(root, "acme", via="cli", actor="user")

    def summary(path: Path) -> str:
        sheet = load_workbook(path)["Summary"]
        return " ".join(str(c) for row in sheet.iter_rows(values_only=True) for c in row if c)

    assert LINE not in summary(on_book)
    assert LINE not in on_mail.read_text(encoding="utf-8")
    assert LINE in summary(off_book)
    assert LINE in off_mail.read_text(encoding="utf-8")
    assert closed.ok
    assert closed.lines[-1] == gates_off()

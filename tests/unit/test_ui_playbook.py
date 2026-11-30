"""The Playbook screen (SPEC-22 section 0): it lists what is in force and what is proposed, its
Confirm button decides as the user (actor `user`), its form records an entry, a refusal shows its
code, and Home counts the proposed entries. Needs the `ui` extra (CI's ui job syncs it); skipped
without it."""

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.actor import CLAUDE
from fin.db.conn import connect
from fin.paths import audit_db_path
from fin.playbook.store import load
from fin.services import playbook as services
from fin.ui.server import create_app
from tests.engagement_root import engagement_root

TOKEN = "t0ken"
PORT = 8766
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, TestClient]:
    root = engagement_root(tmp_path)
    document = tmp_path / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    proposals = tmp_path / "p.json"
    item = {"decision": "Use the lower of two audited figures", "words": "take the lower one",
            "topic": "sources", "section": "section 1", "rule": "source_conflict",
            "value": "conservative"}  # fmt: skip
    proposals.write_text(json.dumps([item]), encoding="utf-8")
    assert services.propose_entries(root, proposals, document, via="cli", actor=CLAUDE).ok
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://{HOST}")
    client.get(f"/?token={TOKEN}")
    return root, client


def test_the_screen_lists_proposals_and_home_counts_them(setup: tuple[Path, TestClient]) -> None:
    _, client = setup

    page = client.get("/playbook?company=acme")
    home = client.get("/?company=acme")

    assert page.status_code == 200
    assert "Use the lower of two audited figures" in page.text
    assert 'name="op" value="confirm"' in page.text
    assert "fin&#39;s default" in page.text
    assert "1 proposed playbook entries to confirm or reject" in home.text
    assert client.get("/playbook").status_code == 200


def test_confirm_on_the_screen_is_the_users_decision(setup: tuple[Path, TestClient]) -> None:
    root, client = setup

    done = client.post(
        "/playbook", data={"op": "confirm", "company": "acme", "item": "P-001"}, headers=ORIGIN
    )
    with connect(audit_db_path(root)) as con:
        rows = con.execute(
            "SELECT action, actor FROM playbook_changes WHERE entry_id = 'P-001' "
            "ORDER BY recorded_at"
        ).fetchall()

    assert done.status_code == 200
    assert "P-001 confirmed: Use the lower of two audited figures" in done.text
    assert rows == [("proposed", CLAUDE), ("confirmed", "user")]
    assert load(root).entries[0].decided_by == "user"


def test_the_form_records_an_entry_and_a_refusal_shows_its_code(
    setup: tuple[Path, TestClient],
) -> None:
    root, client = setup
    form = {"op": "add", "company": "acme", "decision": "Bill late after nine months",
            "words": "nine months is late", "topic": "revenue", "scope": "acme",
            "rule": "late_billing_months", "value": "9"}  # fmt: skip

    added = client.post("/playbook", data=form, headers=ORIGIN)
    refused = client.post("/playbook", data=form | {"words": " "}, headers=ORIGIN)

    entry = load(root).entries[1]
    assert "P-002 added: Bill late after nine months" in added.text
    assert (entry.scope, entry.engagement, entry.actor, entry.value) == ("acme", 1, "user", "9")
    assert "E710" in refused.text
    assert len(load(root).entries) == 2

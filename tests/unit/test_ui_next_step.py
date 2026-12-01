"""SPEC-23 row 2 on the screens: a failed action and a failed or refused job show the code, the
run_id and the next step, in the screen's wording, from the one table (docs/errors.md "On a screen",
`fin.audit.codes.screen_step`). Needs the `ui` extra; skipped without it."""

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient
from markupsafe import escape

from fin.audit import codes
from fin.db.conn import connect, utcnow
from fin.paths import audit_db_path
from fin.ui.server import create_app
from tests.engagement_root import engagement_root

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def test_a_refused_action_shows_the_screen_step_of_its_code(client: TestClient) -> None:
    data = {"action": "adjust-accept", "company": "acme", "item": "99", "reason": ""}

    page = client.post("/act", data=data, headers=ORIGIN).text

    assert "Not done: E801" in page
    assert codes.row("E801").screen
    assert str(escape(codes.row("E801").screen)) in page
    assert "run_id " in page


def test_a_refused_job_shows_the_screen_step_of_its_code(client: TestClient, root: Path) -> None:
    lines = json.dumps(["acme has no open engagement; nothing changed."])
    with connect(audit_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO jobs (company, action, arguments, state, code, lines, run_id, queued_at, "
            "ended_at) VALUES ('acme', 'ingest', '{}', 'refused', 'E803', ?, 'r-1', ?, ?)",
            [lines, utcnow(), utcnow()],
        )

    page = client.get("/partials/jobs?company=acme").text

    assert str(escape(codes.screen_step("E803", {"company": "acme"}))) in page
    assert "r-1" in page

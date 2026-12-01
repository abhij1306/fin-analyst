"""The Files screen's proposed column mappings (SPEC-23 row 1): the preview is shown with Confirm
and Reject, Home counts them, and the button records the user as the one who confirmed. Needs the
`ui` extra; skipped without it."""

import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.db.conn import connect, utcnow
from fin.paths import dictionary_db_path
from fin.ui.server import create_app
from tests.engagement_root import engagement_root

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
PREVIEW = {
    "file": "staff.xlsx",
    "kind": "payroll",
    "profile": "hr_export",
    "headers": [
        {"header": "Gross Pay", "field": "gross_salary"},
        {"header": "Notes", "field": None},
    ],
    "unmapped": ["Notes"],
    "period": "FY25",
    "first_date": "2025-03-31",
    "last_date": "2025-03-31",
    "unit": 1,
    "unit_from": "profile hr_export",
    "first_rows": [{"employee_code": "E-7", "gross_salary": 1200}],
    "checks": [{"check_name": "payroll_total", "finding": "the total does not tie"}],
    "lines": [],
}


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDECODE", "1")
    found = engagement_root(tmp_path)
    with connect(dictionary_db_path(found), write=True) as con:
        con.execute(
            "INSERT INTO column_profiles (name, kind, text, sha256, origin, status, actor, "
            "on_request, company, file_name, preview, run_id, created_at) VALUES ('hr_export', "
            "'payroll', 'kind = \"payroll\"', 'abc', 'data_folder', 'proposed', 'ai:claude', "
            "false, 'acme', 'staff.xlsx', ?, 'r0', ?)",
            [json.dumps(PREVIEW), utcnow()],
        )
    return found


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def test_the_confirm_button_records_the_user(client: TestClient, root: Path) -> None:
    files = client.get("/partials/files?company=acme").text
    assert "Proposed column mappings" in files
    assert "Gross Pay" in files
    assert "E-7" in files
    assert "the total does not tie" in files
    assert 'value="profile-confirm"' in files
    assert "1 proposed column profiles to confirm or reject" in client.get("/?company=acme").text

    response = client.post(
        "/act", data={"company": "acme", "action": "profile-confirm", "item": "1"}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    assert "Done" in response.text, response.text
    with connect(dictionary_db_path(root)) as con:
        row = con.execute("SELECT status, actor, on_request FROM column_profiles").fetchone()
    assert row == ("confirmed", "user", False)
    assert 'value="profile-confirm"' not in client.get("/partials/files?company=acme").text


def test_an_id_never_picks_a_profile_whose_name_is_that_number(
    client: TestClient, root: Path
) -> None:
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO column_profiles (name, kind, text, sha256, origin, status, actor, "
            "on_request, company, file_name, preview, run_id, created_at) VALUES ('1', "
            "'payroll', 'kind = \"payroll\"', 'def', 'data_folder', 'proposed', 'ai:claude', "
            "false, 'acme', 'other.xlsx', NULL, 'r0', ?)",
            [utcnow()],
        )
    response = client.post(
        "/act", data={"company": "acme", "action": "profile-reject", "item": "1"}, headers=ORIGIN
    )
    assert response.status_code == 200, response.text
    assert "Done" in response.text, response.text
    with connect(dictionary_db_path(root)) as con:
        found = con.execute(
            "SELECT name, status FROM column_profiles ORDER BY profile_id"
        ).fetchall()
    assert found == [("hr_export", "rejected"), ("1", "proposed")]

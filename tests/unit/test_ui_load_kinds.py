"""The Files screen loads a file as the kind the user states (UI-4, UI-7), a confirmed column
mapping ends with Load as and E807 names the screen's controls (UI-5), a refresh wrapper's forms
show the whole screen (UI-2), and a finding shows its values (UI-15). Synthetic mock files only."""

import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.paths import company_db_path, dictionary_db_path, inbox_dir, review_dir
from fin.services.jobs import list_jobs
from fin.ui.server import create_app
from mock.generator import profiles_extra as px

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
FAKE = [sys.executable, str(Path(__file__).parents[1] / "fake_claude.py")]
EXTRA = Path(__file__).resolve().parents[2] / "mock" / "extra"
TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "fin" / "ui" / "templates"
STAFF = Path(px.PAYROLL_FILE).name
runner = CliRunner()


@pytest.fixture
def root(init_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ensure_database(company_db_path(init_root, "corvane"), "company")
    with connect(company_db_path(init_root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
            "VALUES ('FY24,FY25', 100000, 'open', 'r0', ?)",
            [utcnow()],
        )
    return init_root


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT, FAKE), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def settled(root: Path) -> list[dict[str, Any]]:
    for _ in range(240):
        time.sleep(0.5)
        jobs = list_jobs(root, "corvane")
        if jobs and all(j["state"] not in ("queued", "running") for j in jobs):
            return jobs
    raise AssertionError(f"jobs did not end: {list_jobs(root, 'corvane')}")


def load_as(client: TestClient, file: str, kind: str, reading: str = ""):
    data = {"action": "load", "company": "corvane", "item": file, "choice": kind}
    return client.post("/job", data=data | {"reading": reading}, headers=ORIGIN)


def rows(client: TestClient) -> str:
    return client.get("/partials/file-rows?company=corvane").text


def test_load_as_loads_a_source_file_after_its_mapping_is_confirmed(
    root: Path, client: TestClient
) -> None:
    sent = [("files", (STAFF, (EXTRA / px.PAYROLL_FILE).read_bytes(), "application/vnd.ms-excel"))]
    client.post("/upload", data={"company": "corvane"}, files=sent, headers=ORIGIN)
    page = rows(client)
    assert 'name="action" value="load"' in page and 'value="payroll"' in page
    load_as(client, STAFF, "payroll")
    [refused] = settled(root)
    assert (refused["state"], refused["code"]) == ("refused", "E807")
    card = client.get("/partials/jobs?company=corvane").text
    assert "confirm it under Proposed column mappings on the Files screen" in card
    assert "Load as on its row" in card and "fin profile" not in card

    draft = str(EXTRA / "profiles" / "corvane_staff_list.toml")
    export = str(inbox_dir(root, "corvane") / STAFF)
    args = ["profile", "propose", "corvane", export, "--kind", "payroll", "--from", draft]
    assert runner.invoke(app, args).exit_code == 0
    with connect(dictionary_db_path(root)) as con:
        [(profile_id,)] = con.execute("SELECT profile_id FROM column_profiles").fetchall()
    data = {"action": "profile-confirm", "company": "corvane", "item": str(profile_id)}
    done = client.post("/act", data=data, headers=ORIGIN).text
    assert f"load {STAFF} again: choose payroll in Load as on its row" in done
    assert "fin ingest" not in done
    assert re.search(r'<option value="payroll" selected>', rows(client))

    load_as(client, STAFF, "payroll")
    assert settled(root)[0]["state"] == "done"
    with connect(company_db_path(root, "corvane")) as con:
        assert con.execute("SELECT count(*) FROM payroll_lines").fetchone() == (9,)
    assert 'value="load"' not in rows(client)


def test_a_reading_uploads_into_review_and_load_as_checks_its_choices(
    root: Path, client: TestClient, tmp_path: Path
) -> None:
    reading = tmp_path / "plant_reading.csv"
    reading.write_text("scope,period_end\n", encoding="utf-8")
    sent = [("files", (reading.name, reading.read_bytes(), "text/csv"))]
    said = client.post("/upload", data={"company": "corvane"}, files=sent, headers=ORIGIN).text
    assert (review_dir(root, "corvane") / reading.name).is_file()
    assert "as a reading for Load as" in said and "Nothing is loaded yet" not in said
    again = [*sent, ("files", ("new.xlsx", b"x", "application/vnd.ms-excel"))]
    refused = client.post("/upload", data={"company": "corvane"}, files=again, headers=ORIGIN)
    assert "Not done: E008" in refused.text
    assert not (inbox_dir(root, "corvane") / "new.xlsx").exists()
    inbox_dir(root, "corvane").mkdir(parents=True, exist_ok=True)
    shutil.copy(EXTRA / px.PAYROLL_FILE, inbox_dir(root, "corvane") / STAFF)
    assert f'<option value="{reading.name}">' in rows(client)
    figures = load_as(client, STAFF, "operating_figures")
    assert figures.status_code == 400 and "choose the reading" in figures.text
    bank = load_as(client, STAFF, "bank", reading.name)
    assert bank.status_code == 400 and "column mapping, not from a reading" in bank.text
    assert load_as(client, "../x.xlsx", "statements").status_code == 400
    assert list_jobs(root, "corvane") == []


def test_every_refresh_wrapper_keeps_its_select_from_its_forms() -> None:
    wrappers = [
        (path.name, tag)
        for path in TEMPLATES.glob("*.html")
        for tag in re.findall(r"<[a-z]+ [^>]*{{ REFRESH }}[^>]*>", path.read_text(encoding="utf-8"))
        if "hx-select=" in tag
    ]
    assert len(wrappers) >= 6
    assert [w for w in wrappers if 'hx-disinherit="*"' not in w[1]] == []


def test_a_finding_shows_its_values_and_sources(root: Path, client: TestClient) -> None:
    message = (
        "total_equity_and_liabilities expected 36,980,000.00, actual 36,680,000.00, difference "
        "-300,000.00, tolerance 100,000.00"
    )
    with connect(company_db_path(root, "corvane"), write=True) as con:
        con.execute(
            "INSERT INTO findings (file_name, check_name, code, finding, fin_value, other_value, "
            "fin_printed, other_printed, fin_source, other_source, other_file, message, status, "
            "run_id, recorded_at, status_run_id, status_at) VALUES ('report.pdf', "
            "'cross_document', 'E404', 'differ', 36680000, 36980000, '366.80', '369.8', 'page 2', "
            "'Balance Sheet!B19', 'book.xlsx', ?, 'open', 'r0', ?, 'r0', ?)",
            [message, utcnow(), utcnow()],
        )
    page = rows(client)
    assert message in page
    assert "this document: 366.80" in page and "Balance Sheet!B19" in page

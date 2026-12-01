"""The UI's decision buttons and uploads (docs/product.md, "Web UI"): each calls the CLI's function
in an audited run, refuses what the CLI refuses, shows the code, the run_id and the code's screen
step (errors.md "On a screen"), and is protected against requests from other sites. Needs the `ui`
extra; skipped without it."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient
from markupsafe import escape

from fin import uploads
from fin.audit import codes
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.diligence import queries
from fin.paths import audit_db_path, company_db_path
from fin.services.result import perform
from fin.ui.server import create_app
from tests.engagement_root import engagement_root, mapping_decisions, with_proposal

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


def act(client: TestClient, action: str, item: str, reason: str = "", **headers: str):
    data = {"action": action, "company": "acme", "item": item, "reason": reason}
    return client.post("/act", data=data, headers=ORIGIN | headers)


def runs(root: Path) -> list[tuple[str, str]]:
    with connect(audit_db_path(root)) as con:
        return con.execute(
            "SELECT command, status FROM runs WHERE record = 'end' ORDER BY started_at"
        ).fetchall()


def raise_query(root: Path) -> int:
    row = queries.raise_manual(
        Run("query raise", {}, root),
        "acme",
        amount=Decimal(500000),
        period="FY25",
        scope=None,
        sources="a.xlsx Sheet1!B2",
        question="Why?",
    )
    return int(row["query_id"])


def test_a_post_needs_an_origin_that_is_this_server(client: TestClient) -> None:
    for headers in ({}, {"Origin": "http://evil.example"}, {"Origin": "http://127.0.0.1:1"}):
        data = {"action": "gate-approve", "company": "acme", "item": "G1"}
        response = client.post("/act", data=data, headers=headers)
        assert response.status_code == 403
        assert "E007" in response.text
    upload = client.post(
        "/upload", data={"company": "acme"}, headers={"Origin": "http://evil.example"}
    )
    assert upload.status_code == 403


def test_a_post_needs_the_token_cookie(root: Path) -> None:
    bare = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://{HOST}")
    response = bare.post("/act", data={"action": "gate-approve"}, headers=ORIGIN)
    assert response.status_code == 401
    assert "E007" in response.text
    assert runs(root) == []


def test_a_defect_in_an_action_shows_e012_and_the_run_id_instead_of_raising(root: Path) -> None:
    def body(run: Run) -> list[str]:
        raise TypeError("sequence item 4: expected str instance, NoneType found")

    outcome = perform(root, "probe", {}, body)

    assert (outcome.ok, outcome.code) == (False, "E012")
    assert outcome.run_id is not None
    [line] = outcome.lines
    assert line.startswith(
        "unexpected TypeError: sequence item 4: expected str instance, NoneType found. This is a "
        f"defect in fin: report E012 and run_id {outcome.run_id}; the traceback is in logs/"
    )
    assert ("probe", "error") in runs(root)


def test_gate_approve_refuses_what_the_cli_refuses_and_shows_code_and_run_id(
    client: TestClient, root: Path
) -> None:
    page = act(client, "gate-approve", "G2").text
    assert "Not done: E802" in page
    assert "cannot be approved before" in page
    assert "run_id " in page
    assert ("gate approve", "blocked") in runs(root)
    assert "<h1>Gates</h1>" in page


def test_the_gates_screen_confirms_approval_in_a_dialog(client: TestClient, root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (9, 'fy25.xlsx', 'sha-9', 1, "
            "'FY25', 'standalone', 'loaded', 'x', 'r0', now())"
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES (9, 9, 'revenue', 'FY25', "
            "DATE '2025-03-31', 'standalone', 1, true, 'r0', 'FY25', 12)"
        )
    page = client.get("/partials/gates?company=acme").text
    assert '<dialog id="d-gate-approve-G1"' in page
    assert 'hx-post="/act"' in page
    assert '<dialog id="d-gate-approve-G2"' not in page


def test_a_query_goes_from_draft_to_approved_to_sent_in_logged_runs(
    client: TestClient, root: Path
) -> None:
    query_id = str(raise_query(root))
    assert "approved" in act(client, "query-approve", query_id).text
    assert "Mark sent" in client.get("/partials/queries?company=acme").text
    assert "sent" in act(client, "query-sent", query_id).text
    assert ("query approve", "ok") in runs(root)
    assert ("query sent", "ok") in runs(root)
    again = act(client, "query-approve", query_id).text
    assert "Not done: E805" in again


def test_withdrawing_needs_a_reason_and_runs_nothing_without_it(
    client: TestClient, root: Path
) -> None:
    query_id = str(raise_query(root))
    before = runs(root)
    page = act(client, "query-withdraw", query_id).text
    assert "Not done: E008" in page
    assert runs(root) == before
    done = act(client, "query-withdraw", query_id, reason="duplicate").text
    assert "withdrawn" in done


@pytest.mark.parametrize(
    ("action", "code"),
    [
        ("adjust-accept", "E801"),
        ("fdd-final", "E971"),
        ("fdd-draft", "E971"),
        ("mapping-reject", "E304"),
        ("finding-accept", "E406"),
        ("query-close", "E805"),
    ],
)
def test_an_unknown_item_is_refused_with_the_cli_error(
    client: TestClient, action: str, code: str
) -> None:
    assert f"Not done: {code}" in act(client, action, "99").text


def test_a_bad_action_or_id_is_e008(client: TestClient) -> None:
    assert "E008" in act(client, "no-such-action", "1").text
    assert "E008" in act(client, "query-approve", "1 OR 1=1").text
    assert "E008" in act(client, "query-approve", "²").text
    assert "E008" in act(client, "query-approve", "9" * 19).text
    assert "E008" in act(client, "gate-approve", "G9").text
    assert "E008" in act(client, "adjust-reject", "1").text


def test_a_choice_an_action_does_not_take_is_e008_and_runs_nothing(
    client: TestClient, root: Path
) -> None:
    data = {"action": "query-approve", "company": "acme", "item": "1", "choice": "revenue"}
    page = client.post("/act", data=data, headers=ORIGIN).text
    assert "E008" in page
    assert "query-approve takes no choice; nothing changed" in page
    assert runs(root) == []


def test_an_unknown_company_is_e001(client: TestClient) -> None:
    data = {"action": "gate-approve", "company": "ghost", "item": "G1"}
    assert "E001" in client.post("/act", data=data, headers=ORIGIN).text


def upload(client: TestClient, files: list[tuple[str, bytes]], company: str = "acme"):
    parts = [("files", (name, body, "application/octet-stream")) for name, body in files]
    return client.post("/upload", data={"company": company}, files=parts, headers=ORIGIN)


def test_an_upload_lands_in_the_inbox_and_is_not_ingested(client: TestClient, root: Path) -> None:
    page = upload(client, [("Q1 results.xlsx", b"x"), ("c:\\docs\\audit.pdf", b"%PDF")]).text
    assert "Q1 results.xlsx is waiting in inbox/acme/" in page
    assert "Nothing is loaded yet: press Ingest." in page
    assert sorted(p.name for p in (root / "inbox" / "acme").iterdir()) == [
        "Q1 results.xlsx",
        "audit.pdf",
    ]
    assert ("ui upload", "ok") in runs(root)
    assert not any(c == "ingest" for c, _ in runs(root))


@pytest.mark.parametrize(
    "name", ["../evil.xlsx", ".hidden.xlsx", "a..b.xlsx", "notes.txt", "run.exe", "x;rm.xlsx"]
)
def test_an_unsafe_or_unsupported_name_is_refused_and_nothing_is_written(
    client: TestClient, root: Path, name: str
) -> None:
    page = upload(client, [("ok.xlsx", b"x"), (name, b"x")]).text
    if name.startswith("../"):
        assert "evil.xlsx is waiting" in page
        assert not (root / "evil.xlsx").exists()
        return
    assert "Not done: E008" in page
    assert not (root / "inbox" / "acme").exists()


def test_an_existing_file_is_not_overwritten(client: TestClient, root: Path) -> None:
    upload(client, [("a.xlsx", b"first")])
    assert "Not done: E008" in upload(client, [("a.xlsx", b"second")]).text
    assert (root / "inbox" / "acme" / "a.xlsx").read_bytes() == b"first"


def test_a_file_over_the_limit_is_refused(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uploads, "MAX_FILE_BYTES", 3)
    assert "Not done: E008" in upload(client, [("big.xlsx", b"12345")]).text
    assert not (root / "inbox" / "acme").exists()


def test_an_upload_records_the_user_and_the_ui_like_every_other_write(
    client: TestClient, root: Path
) -> None:
    upload(client, [("a.xlsx", b"x")])
    with connect(audit_db_path(root)) as con:
        [(args,)] = con.execute(
            "SELECT args FROM runs WHERE command = 'ui upload' AND record = 'start'"
        ).fetchall()
    recorded = json.loads(args)
    assert (recorded["via"], recorded["actor"], recorded["files"]) == ("ui", "user", ["a.xlsx"])


def test_an_upload_to_an_unknown_company_is_e001(client: TestClient) -> None:
    assert "E001" in upload(client, [("a.xlsx", b"x")], company="ghost").text


def test_an_upload_before_any_company_exists_saves_nothing(tmp_path: Path) -> None:
    bare = TestClient(
        create_app(tmp_path, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    bare.get(f"/?token={TOKEN}")
    page = upload(bare, [("a.xlsx", b"x")], company="").text
    assert "E008" in page
    assert "there is no company yet" in page
    assert not (tmp_path / "inbox").exists()


def test_a_press_is_the_users_even_when_fin_ui_runs_inside_claude_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    root = with_proposal(tmp_path)
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    assert "#1 rejected" in act(client, "mapping-reject", "1").text
    assert mapping_decisions(root) == [("rejected", "user", False)]
    with connect(audit_db_path(root)) as con:
        [(args,)] = con.execute(
            "SELECT args FROM runs WHERE command = 'review reject' AND record = 'end'"
        ).fetchall()
    assert json.loads(args)["actor"] == "user"


def test_a_refused_action_shows_the_screen_step_of_its_code(client: TestClient) -> None:
    page = act(client, "adjust-accept", "99").text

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

"""The end-to-end run's UI findings (docs/test-run/2026-11-29-e2e.md, E2E-13 to E2E-27) and the
UI gaps 6 and 7: each test presses the screen as the user would and reads the route's response, the
data and the run it recorded. Needs the `ui` extra; skipped without it."""

import io
import json
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

from fin.audit.errors import DatabaseLocked
from fin.db.conn import connect
from fin.fdd import findings
from fin.paths import audit_db_path, company_db_path
from fin.services import decisions
from fin.services.reviews import KINDS
from fin.ui import screens
from fin.ui.format import BUSY, REFRESH, register
from fin.ui.server import create_app
from fin.ui.setup import TEMPLATE_DIR
from fin.ui.system_routes import without_manifest
from tests.diligence_ui_fixtures import write_walk
from tests.engagement_root import engagement_root
from tests.qoe_fixtures import run

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
PAYROLL = (
    "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, archive_path, "
    "period, period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES (1, 1, "
    "'payroll', 'pay-FY25.xlsx', 'sha-p', 'x', 'FY25', DATE '2024-04-01', DATE '2025-03-31', "
    "'audited', 'p', 'loaded', 'r0', now())"
)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDECODE", "1")
    return engagement_root(tmp_path)


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def post(client: TestClient, path: str, **data: str) -> str:
    response = client.post(path, data={"company": "acme", **data}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.text


def runs(root: Path, command: str) -> list[dict[str, Any]]:
    with connect(audit_db_path(root)) as con:
        rows = con.execute(
            "SELECT args FROM runs WHERE record = 'start' AND command = ? ORDER BY started_at",
            [command],
        ).fetchall()
    return [json.loads(args) for (args,) in rows]


def by_user(root: Path, command: str) -> None:
    made = runs(root, command)
    assert made, command
    assert {(a["actor"], a["via"]) for a in made} == {("user", "ui")}, command


def one(root: Path, sql: str) -> Any:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def test_a_screen_read_while_a_job_holds_the_database_keeps_its_content_and_asks_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(*_: object) -> dict[str, Any]:
        raise DatabaseLocked("companies/acme.duckdb is locked by another process")

    monkeypatch.setitem(screens.LOADERS, "files", locked)
    monkeypatch.setitem(KINDS, "ledgers", replace(KINDS["ledgers"], waiting=locked))
    part = client.get("/partials/files?company=acme", headers={"HX-Request": "true"})
    assert part.status_code == 200
    assert part.text == ""
    assert part.headers["HX-Reswap"] == "none"
    assert part.headers["HX-Trigger"] == BUSY
    page = client.get("/files?company=acme")
    assert page.status_code == 503
    assert "E501" not in page.text
    assert "loads again by itself" in page.text
    assert f"{BUSY} delay:2s consume" in REFRESH
    mappings = client.get("/partials/mappings?company=acme", headers={"HX-Request": "true"})
    assert mappings.headers.get("HX-Trigger") == BUSY
    assert "E501" not in mappings.text


def test_a_held_document_is_labelled_held_on_the_files_screen(
    client: TestClient, root: Path
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (1, 'ar-FY25.pdf', 'sha-1', 1, "
            "'FY25', 'standalone', 'held', 'x', 'r0', now())"
        )
    page = client.get("/partials/files?company=acme").text
    row = page[page.index("ar-FY25.pdf") :]
    assert "Held" in row[:600]
    assert "Loaded" not in row[:600]


def test_the_payroll_unit_is_asked_on_the_files_screen_and_recorded_as_the_cli_does(
    client: TestClient, root: Path
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(PAYROLL)
    files = client.get("/partials/files?company=acme").text
    assert 'value="payroll-unit"' in files
    assert "pay-FY25.xlsx" in files
    assert (
        f'id="payroll-unit" hx-get="/partials/files?company=acme" hx-trigger="{REFRESH}"' in files
    )
    gates = client.get("/gates?company=acme").text
    assert "fin payroll confirm-unit" not in gates
    assert "under Payroll unit on the Files screen" in gates
    refused = post(client, "/act", action="payroll-unit", item="1", choice="weekly")
    assert "E008" in refused
    assert one(root, "SELECT count(*) FROM payroll_units") == [(0,)]
    done = post(client, "/act", action="payroll-unit", item="1", choice="annual")
    assert "Done" in done
    assert "the user confirmed the unit is annual" in done
    assert one(root, "SELECT file_id, unit FROM payroll_units") == [(1, "annual")]
    assert 'value="payroll-unit"' not in client.get("/partials/files?company=acme").text
    by_user(root, "payroll confirm-unit")
    cli = decisions.confirm_payroll_unit(root, "acme", "1", unit="monthly", via="cli", actor="user")
    assert cli.ok
    assert runs(root, "payroll confirm-unit")[-1]["via"] == "cli"


def test_credit_terms_change_on_the_engagement_screen(client: TestClient, root: Path) -> None:
    assert 'hx-post="/engagement/terms"' in client.get("/engagement?company=acme").text
    refused = post(client, "/engagement/terms", due_days="ninety")
    assert "E008" in refused
    assert "E008" in post(client, "/engagement/terms", due_days="9" * 5000)
    done = post(client, "/engagement/terms", due_days="45")
    assert "Done" in done
    assert "press Run the reconciliations on the Differences screen" in done
    assert "fin reconcile" not in done
    assert one(root, "SELECT invoice_due_days FROM engagement") == [(45,)]
    by_user(root, "engagement terms")


def raised(client: TestClient) -> None:
    post(
        client, "/query/raise", amount="500000", period="FY25", scope="standalone",
        source="tb.xlsx TB!C5", question="What are the other expenses?",
    )  # fmt: skip


def test_an_engagement_with_a_draft_query_is_not_closed_from_the_screen(
    client: TestClient, root: Path
) -> None:
    raised(client)
    shown = post(client, "/engagement/close")
    assert "E801" in shown
    assert one(root, "SELECT status FROM engagement") == [("open",)]
    by_user(root, "query raise")


def test_an_engagement_closed_and_opened_from_the_screen_is_the_users(
    client: TestClient, root: Path
) -> None:
    assert "Done" in post(client, "/engagement/close")
    by_user(root, "engagement close")
    assert "Done" in post(client, "/engagement/open", periods="FY25")
    by_user(root, "engagement open")
    again = post(client, "/engagement/open", periods="FY25")
    assert "E803" in again
    assert "Close on the Engagement screen" in again
    assert "fin engagement close" not in again


FINDING = {
    "area": "qoe", "title": "One-off legal fees added back",
    "observation": "Legal fees for a settled dispute are booked in other expenses.",
    "implication": "Adjusted EBITDA depends on the fees not recurring.", "impact_type": "ebitda",
    "severity": "high", "deal_consideration": "spa_protection", "evidence": "Notes, legal fees",
}  # fmt: skip


def test_every_other_form_that_changes_data_records_the_user_inside_claude_code(
    client: TestClient, root: Path, tmp_path: Path
) -> None:
    raised(client)
    assert "Done" in post(client, "/query/edit", item="1", question="What is in other costs?")
    assert "E008" in post(client, "/query/edit", item="1", question=" ")
    by_user(root, "query edit")
    made = client.post("/company", data={"code": "beta", "name": "Beta Ltd"}, headers=ORIGIN)
    assert made.headers.get("HX-Redirect") == "/files?company=beta"
    by_user(root, "company create")
    assert "Done" in post(client, "/forensic/set", key="period_end_days", value="4")
    assert "E990" in post(client, "/forensic/set", key="period_end_days", value="four")
    by_user(root, "forensic set")
    finding_id = findings.propose(run(root), "acme", FINDING)["finding_id"]
    edited = post(client, "/fdd-edit", item=str(finding_id), title="Settled dispute fees")
    assert "Done" in edited
    assert "E008" in post(client, "/fdd-edit", item=str(finding_id))
    by_user(root, "fdd finding update")
    sent = {"files": ("a.xlsx", b"x", "application/octet-stream")}
    uploaded = client.post("/upload", data={"company": "acme"}, files=sent, headers=ORIGIN)
    assert "Done" in uploaded.text
    by_user(root, "ui upload")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("notes.txt", "synthetic")
    zipped = {"files": ("room.zip", packed.getvalue(), "application/zip")}
    room = client.post("/dataroom-upload", data={"company": "acme"}, files=zipped, headers=ORIGIN)
    assert room.headers.get("HX-Trigger") == "job-queued"
    by_user(root, "dataroom upload")
    walk = write_walk(tmp_path / "walk.csv")
    with walk.open("rb") as handle:
        imported = client.post(
            "/adjust/import", data={"company": "acme", "sheet": ""},
            files={"file": (walk.name, handle, "text/csv")}, headers=ORIGIN,
        ).text  # fmt: skip
    assert "2 adjustments proposed" in imported
    by_user(root, "adjust import")


def test_the_reply_file_is_attached_on_the_queries_screen_as_fin_query_answer_file(
    client: TestClient, root: Path
) -> None:
    raised(client)
    draft = {"company": "acme", "item": "1", "text": ""}
    reply = {"file": ("reply.txt", b"Rent and power.", "text/plain")}
    early = client.post("/query/answer", data=draft, files=reply, headers=ORIGIN).text
    assert "E805" in early
    assert "E008" in post(client, "/query/answer", item="1", text="")
    post(client, "/act", action="query-approve", item="1")
    post(client, "/act", action="query-sent", item="1")
    shown = client.post("/query/answer", data=draft, files=reply, headers=ORIGIN).text
    assert "Done" in shown
    [(answer, source)] = one(root, "SELECT answer, answer_source FROM accountant_queries")
    assert answer == "Rent and power."
    assert "reply.txt" in source
    by_user(root, "query answer")
    assert 'hx-encoding="multipart/form-data"' in client.get("/queries?company=acme").text


def test_a_refusal_on_a_screen_names_the_screens_control_not_a_cli_command(
    client: TestClient, root: Path
) -> None:
    shown = post(client, "/query/export")
    assert "E858" in shown
    assert "Approve the drafts on the Queries screen" in shown
    assert "fin query approve" not in shown
    by_user(root, "query export")


def test_a_missing_data_room_folder_is_named_e814_on_the_files_screen(
    client: TestClient, tmp_path: Path
) -> None:
    missing = str(tmp_path / "no-such-room")
    shown = client.post(
        "/job", data={"action": "dataroom-scan", "company": "acme", "item": missing},
        headers=ORIGIN,
    ).text  # fmt: skip
    assert "E814" in shown
    assert "E008" not in shown


def test_the_add_on_choice_refreshes_when_a_job_ends(client: TestClient) -> None:
    settings = client.get("/partials/settings?company=acme").text
    assert 'id="parser-choice"' in settings
    assert f'hx-trigger="{REFRESH}"' in settings
    assert 'id="addon-offer"' in client.get("/partials/files?company=acme").text


def test_the_ask_button_never_floats_over_a_screens_own_buttons() -> None:
    css = (Path(__file__).parents[2] / "src/fin/ui/static/app.css").read_text(encoding="utf-8")
    rule = css[css.index(".screen-ask {") :]
    assert "position: absolute" not in rule[: rule.index("}")]


def test_every_page_links_a_favicon_and_a_dashboard_page_no_manifest(client: TestClient) -> None:
    assert 'rel="icon" href="/static/favicon.svg"' in client.get("/").text
    assert client.get("/static/favicon.svg").status_code == 200
    page = '<head><link rel="manifest" href="/manifest.webmanifest"><title>x</title></head>'
    assert without_manifest(page) == "<head><title>x</title></head>"


def test_a_plan_row_offers_to_ask_the_assistant_about_its_kind() -> None:
    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)
    register(env)
    row = {
        "file_id": 7, "path": "gst/3b.xlsx", "load_kind": ("gst_return", "gstr1"),
        "proposed_kind": None, "period": "FY25", "duplicates": [], "status": "planned",
        "approved": False,
    }  # fmt: skip
    plan = {"usable": [row], "skipped": [], "waiting": 0}
    page = env.get_template("_dataroom_plan.html").render(company="acme", data={"plan": plan})
    assert "Ask about the kind" in page
    assert "plan row 7 (gst/3b.xlsx)" in page

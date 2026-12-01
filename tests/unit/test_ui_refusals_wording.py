"""The second round's UI refusals and wording (2026-11-29, UI-1 to UI-16): a form or job that
names no company refuses with E008, a missing field is E008 in the screen's alert, a re-sent form
records once, and what a screen shows names its controls, never a CLI command. The last test is the
guard: it walks the refusals and job outcomes a screen shows and finds no command, flag or exit code
in any. Needs the ui extra; skipped without it."""

import html
import inspect
import io
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

import typer
from fastapi.testclient import TestClient

from fin import wording
from fin.audit import codes
from fin.audit.errors import ReplyFileError
from fin.audit.logger import Run
from fin.cli import app
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence import ledgers, queries
from fin.diligence.answers import read_reply
from fin.map.dictionary import load_accounts
from fin.paths import audit_db_path, company_db_path
from fin.services.jobs import list_jobs
from fin.ui.server import create_app
from fin.validate.not_run import needs_figure
from fin.wording import on_screen
from tests.engagement_root import engagement_root
from tests.tally_fixtures import write_trial_balance

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
SUBCOMMANDS = sorted(typer.main.get_command(app).commands)  # type: ignore[attr-defined]
CLI_TEXT = re.compile(
    r"\x60|\bfin (?:" + "|".join(SUBCOMMANDS) + r")\b|(?<![\w-])--[a-z]|\bexit [1-9]"
)
CHECK = re.compile(r'<tr data-ok="false">(.*?)</tr>', re.DOTALL)
CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL)
ALERT = re.compile(r'<div class="alert"[^>]*>(.*?)</div>', re.DOTALL)
QUERY = {"amount": "150000", "period": "FY25", "source": "tb.xlsx Sheet1!B4", "question": "Why?"}


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDECODE", "1")
    root = engagement_root(tmp_path)
    ensure_database(company_db_path(root, "aaa"), "company")
    return root


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def shown(page: str) -> list[str]:
    """The text of each alert on the page, as the user reads it."""
    return [
        " ".join(html.unescape(re.sub(r"<[^>]+>", " ", alert)).split())
        for alert in ALERT.findall(page)
    ]


def post(client: TestClient, path: str, **data: str) -> str:
    return client.post(path, data=data, headers=ORIGIN).text


def all_jobs(root: Path) -> list[tuple[str, str]]:
    with connect(audit_db_path(root)) as con:
        return con.execute("SELECT company, action FROM jobs ORDER BY job_id").fetchall()


def ended(root: Path, company: str) -> dict[str, Any]:
    for _ in range(240):
        jobs = list_jobs(root, company)
        if jobs and jobs[0]["state"] not in ("queued", "running"):
            return jobs[0]
        time.sleep(0.25)
    raise AssertionError(f"the job did not end: {list_jobs(root, company)}")


def drafts(root: Path) -> int:
    with connect(company_db_path(root, "acme")) as con:
        row = con.execute("SELECT count(*) FROM accountant_queries").fetchone()
    assert row is not None
    return row[0]


def test_a_job_that_names_no_company_is_refused_and_runs_on_no_company(
    client: TestClient, root: Path
) -> None:
    jobs = [("ingest", ""), ("reingest", "1"), ("export", ""), ("forensic-run", "")]

    pages = [post(client, "/job", action=action, company="", item=item) for action, item in jobs]

    refused = ["Could not show this E008: choose the company; nothing was started"]
    assert [shown(page) for page in pages] == [refused] * len(jobs)
    assert all_jobs(root) == []


def test_a_data_room_upload_that_names_no_company_saves_nothing(
    client: TestClient, root: Path
) -> None:
    room = io.BytesIO()
    with zipfile.ZipFile(room, "w") as archive:
        archive.writestr("tb.xlsx", b"x")
    files = {"files": ("room.zip", room.getvalue(), "application/zip")}

    page = client.post("/dataroom-upload", data={"company": ""}, files=files, headers=ORIGIN).text

    assert shown(page) == ["Could not show this E008: choose the company; nothing was started"]
    assert not (root / "dataroom").exists()
    assert all_jobs(root) == []


def test_a_file_read_that_names_no_company_looks_in_no_company(client: TestClient) -> None:
    paths = ["/evidence-file?company=&query_id=1", "/report-file?company=&name=health.html"]

    responses = [client.get(path) for path in paths]

    assert [r.status_code for r in responses] == [400, 400]
    refused = ["Could not show this E008: choose the company; nothing shown"]
    assert [shown(r.text) for r in responses] == [refused, refused]


def test_a_missing_field_is_e008_in_the_alert_never_validation_json(client: TestClient) -> None:
    responses = [
        client.post("/job", data={"company": "acme"}, headers=ORIGIN),
        client.post("/company", data={"name": "Beta Ltd"}, headers=ORIGIN),
        client.get("/evidence-file?company=acme"),
    ]

    assert [r.status_code for r in responses] == [400, 400, 400]
    assert [shown(r.text) for r in responses] == [
        [f"Could not show this E008: give the {field}; nothing changed"]
        for field in ("action", "code", "query_id")
    ]


def test_a_report_job_with_no_kind_names_the_kinds_and_never_none(client: TestClient) -> None:
    page = post(client, "/job", action="report", company="acme")

    assert shown(page) == [
        "Could not show this E008: choose the report: one of health, diligence, fdd; nothing "
        "was started"
    ]


def test_an_e008_for_no_company_shows_the_screen_of_a_company_that_exists(
    client: TestClient,
) -> None:
    page = post(client, "/engagement/open", company="", periods="FY25")

    assert "choose the company; nothing changed" in shown(page)[0]
    assert "No companies yet" not in page


def test_the_same_draft_raised_twice_is_one_draft(client: TestClient, root: Path) -> None:
    post(client, "/query/raise", company="acme", **QUERY)

    again = shown(post(client, "/query/raise", company="acme", **QUERY))

    assert drafts(root) == 1
    assert again[0].startswith("Not done: E805 query #1 is already a draft with this wording")


def test_a_job_already_queued_for_the_same_action_is_not_queued_again(
    client: TestClient, root: Path
) -> None:
    with connect(audit_db_path(root), write=True) as con:
        con.execute(
            "INSERT INTO jobs (company, action, arguments, state, queued_at) "
            "VALUES ('acme', 'export', '{}', 'queued', ?)",
            [utcnow()],
        )

    response = client.post("/job", data={"action": "export", "company": "acme"}, headers=ORIGIN)

    assert response.headers["HX-Trigger"] == "job-queued"
    assert all_jobs(root) == [("acme", "export")]


def test_a_form_disables_its_button_while_its_request_runs(client: TestClient) -> None:
    page = client.get("/?company=acme").text
    script = client.get("/static/app.js")

    assert '<script src="/static/app.js" defer></script>' in page
    assert script.status_code == 200
    assert "htmx:beforeRequest" in script.text
    assert "htmx:afterRequest" in script.text


def test_a_query_wording_has_a_bound_with_its_code(client: TestClient, root: Path) -> None:
    page = post(client, "/query/raise", company="acme", **{**QUERY, "question": "x" * 2001})

    assert shown(page)[0].startswith("Not done: E805 the wording is 2,001 characters")
    assert drafts(root) == 0


def test_a_long_account_is_cut_in_the_refusal_and_named_by_the_screen(root: Path) -> None:
    accounts = load_accounts(root)

    with pytest.raises(ledgers.InvalidMapping) as raised:
        ledgers.check_account(accounts, "a" * 5000, "ledger #1")

    message = raised.value.message
    assert len(message) < 160
    assert on_screen(message) == (
        "ledger #1: unknown account " + repr("a" * 60) + "...; choose one of the list under "
        "Use account"
    )
    assert "fin map accounts" in message


def test_a_ledger_row_offers_the_accounts_it_can_map_to(client: TestClient, root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, statement, run_id, changed_at) "
            "VALUES ('Rent', 'proposed', 'rent', 'profit_and_loss', 'r0', now())"
        )

    page = client.get("/partials/mappings?company=acme").text

    assert ">Use account</button>" in page
    assert 'name="choice" required list="ledger-accounts"' in page
    assert 'list="ledger-accounts"' in page
    assert '<datalist id="ledger-accounts">' in page


def test_an_unknown_query_id_names_the_queries_screen(client: TestClient) -> None:
    [alert] = shown(post(client, "/query/edit", company="acme", item="99", question="Why?"))

    assert alert.startswith(
        "Not done: E805 query 99 is not a query of acme's open engagement #1; nothing changed. "
        f"The Queries screen lists them {codes.screen_step('E805')} run_id "
    )


def test_a_reply_fin_does_not_read_asks_for_the_answer_box(tmp_path: Path) -> None:
    reply = tmp_path / "reply.xlsx"
    reply.write_bytes(b"x")

    with pytest.raises(ReplyFileError) as raised:
        read_reply("acme", reply, None)

    assert "Give --text with what it answers" in raised.value.message
    assert on_screen(raised.value.message) == (
        "reply.xlsx is not plain text (.txt, .eml, .md): fin does not read it. Type what it "
        "answers in the answer box; nothing recorded"
    )


def test_the_reply_field_says_a_pdf_word_or_excel_reply_needs_the_answer() -> None:
    template = (Path(__file__).parents[2] / "src/fin/ui/templates/_queries.html").read_text(
        encoding="utf-8"
    )

    assert "A PDF, Word or Excel reply needs the answer typed below" in template


def a_trial_balance_with_no_vouchers(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'trial_balance', 'tb-FY25.xlsx', 'sha-t', 'x', 'FY25', "
            "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'tally', 'loaded', 'r0', now())"
        )
        con.execute(
            "INSERT INTO trial_balance VALUES (1, 'Trial Balance', 6, 'FY25', 'ledger', "
            "'Indirect Expenses', NULL, 'Rent', 1000, 0, 'r0')"
        )


def test_the_gate_lines_of_the_books_name_the_screens_not_commands(
    client: TestClient, root: Path
) -> None:
    a_trial_balance_with_no_vouchers(root)
    post(client, "/query/raise", company="acme", **QUERY)

    page = html.unescape(client.get("/partials/gates?company=acme").text)

    assert "FY25: no loaded Ledger Vouchers (add them to the data room on the Files screen" in page
    assert "1 trial balance ledgers not mapped to an account (ask the assistant to propose" in page
    assert (
        "FY25: tb_vs_statements has not run (press Run the reconciliations on the Differences "
        "screen)"
    ) in page
    assert "queries in draft: #1 (approve or withdraw them on the Queries screen)" in page
    for command in ("fin ingest", "fin map ledgers", "fin reconcile", "fin query list"):
        assert command not in page


def test_a_plan_rows_next_step_names_the_assistant_not_a_command(root: Path) -> None:
    from fin.dataroom.kinds import REASONS
    from fin.dataroom.scan import read_plan

    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO dataroom_files (sha256, folder, path, location, kind, reason, next_step, "
            "duplicates, run_id, scanned_at) VALUES ('s', 'r', 'contract.pdf', 'r/contract.pdf', "
            "'unknown', ?, ?, [], 'r0', now())",
            list(REASONS["pdf_no_statement"]),
        )

    [row] = read_plan(root, "acme")

    assert row.next_step == REASONS["pdf_no_statement"][1]
    assert on_screen(row.next_step) == (
        "Ask the company for the Excel export, or have the assistant read it; the assistant reads "
        "a contract for the recast"
    )
    assert not any(CLI_TEXT.search(on_screen(step)) for _, step in REASONS.values())


def a_room_without_an_engagement(root: Path, tmp_path: Path) -> None:
    tb = write_trial_balance(tmp_path / "tb.xlsx")
    with connect(company_db_path(root, "aaa"), write=True) as con:
        con.execute(
            "INSERT INTO dataroom_files (sha256, folder, path, location, kind, profile, period, "
            "duplicates, approved, run_id, scanned_at) VALUES ('s', ?, 'tb.xlsx', ?, "
            "'trial_balance', 'tally', 'FY25', [], true, 'r0', now())",
            [str(tmp_path), str(tb)],
        )


@pytest.mark.timeout(240)
def test_a_data_room_load_outcome_names_the_engagement_screen(
    client: TestClient, root: Path, tmp_path: Path
) -> None:
    a_room_without_an_engagement(root, tmp_path)

    post(client, "/job", action="dataroom-load", company="aaa")
    lines = ended(root, "aaa")["lines"]

    assert lines[0] == (
        "[1/1] tb.xlsx: E803: aaa has no open engagement. Open one on the Engagement screen"
    )
    assert lines[-1].startswith("done, but not all of it: run ")
    page = client.get("/partials/files?company=aaa").text
    assert "E803: aaa has no open engagement. Open one" in page
    assert not CLI_TEXT.search(html.unescape(page[page.index("tb.xlsx") :][:400]))


REFUSALS: list[tuple[str, dict[str, str]]] = [
    ("/act", {"action": "review-confirm-ledgers", "item": "9", "choice": "rent"}),
    ("/act", {"action": "query-approve", "item": "99"}),
    ("/act", {"action": "adjust-accept", "item": "99"}),
    ("/act", {"action": "finding-accept", "item": "99"}),
    ("/act", {"action": "fdd-drop", "item": "99"}),
    ("/act", {"action": "dataroom-approve", "item": "99"}),
    ("/act", {"action": "nothing", "item": "1"}),
    ("/query/edit", {"item": "99", "question": "Why?"}),
    ("/query/edit", {"item": "x" * 500, "question": "Why?"}),
    ("/query/export", {}),
    ("/query/raise", {**QUERY, "period": "FY99"}),
    ("/query/raise", {**QUERY, "question": "x" * 2001}),
    ("/fdd-edit", {"item": "99", "title": "t"}),
    ("/engagement/open", {"periods": "FY25"}),
    ("/engagement/terms", {"due_days": "x"}),
    ("/job", {"action": "dataroom-load"}),
    ("/job", {"action": "reingest", "item": "99"}),
    ("/job", {"action": "unit", "item": "missing.xlsx", "choice": "lakhs"}),
    ("/job", {"action": "report", "choice": "x" * 500}),
    ("/job", {}),
    ("/company", {"code": "acme", "name": "Acme"}),
]


def a_check_that_did_not_run(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        (doc_id,) = con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at) VALUES ('fy24.xlsx', 'sha-n', 1, 'FY24', "
            "'standalone', 'loaded', 'x', 'r0', now()) RETURNING doc_id"
        ).fetchone()
        con.execute(
            "INSERT INTO checks_not_run VALUES (?, 'balance_sheet', 'FY24', 'standalone', "
            "'no cash figure (`fin review list acme`)', ?, 'r0')",
            [doc_id, needs_figure(["cash"], ("FY24", "standalone"))],
        )


@pytest.mark.timeout(240)
def test_no_refusal_or_job_outcome_on_a_screen_names_a_command_flag_or_exit_code(
    client: TestClient, root: Path, tmp_path: Path
) -> None:
    seen = []
    for path, data in REFUSALS:
        seen += shown(post(client, path, company="acme", **data))
    seen += shown(client.get("/partials/statement-source?company=acme&account=revenue").text)
    a_room_without_an_engagement(root, tmp_path)
    post(client, "/job", action="dataroom-load", company="aaa")
    seen += ended(root, "aaa")["lines"]
    post(client, "/job", action="dataroom-load", company="aaa")
    seen += ended(root, "aaa")["lines"]
    post(client, "/job", action="reconcile", company="acme")
    seen += ended(root, "acme")["lines"]
    a_trial_balance_with_no_vouchers(root)
    gates = client.get("/partials/gates?company=acme").text
    for line in CHECK.findall(gates):
        seen.append(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", line)).split()))
    a_check_that_did_not_run(root)
    home = client.get("/partials/home?company=acme").text
    cells = [
        " ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split()) for c in CELL.findall(home)
    ]
    assert "balance_sheet" in cells
    seen += cells

    assert len(seen) >= len(REFUSALS) + 5
    assert [line for line in seen if CLI_TEXT.search(line) or len(line) > 600] == []


def test_a_query_raised_from_a_finding_has_the_same_bound(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO findings (finding_id, check_name, finding, period, difference, status, "
            "run_id, recorded_at, status_run_id, status_at) VALUES (7, 'tie', 'differs', 'FY25', "
            "500000, 'open', 'r0', now(), 'r0', now())"
        )

    with pytest.raises(queries.DiligenceChangeRefused) as raised:
        queries.raise_from_finding(Run("query", {}, root), "acme", 7, "x" * 2001)

    assert raised.value.message.startswith("the wording is 2,001 characters")
    assert drafts(root) == 0


def test_an_unknown_ledger_id_keeps_the_cli_wording(root: Path) -> None:
    message = wording.unknown_ledgers("9, 12")

    assert message == "no ledger with id 9, 12 (`fin map ledgers`)"
    assert on_screen(message) == "no ledger with id 9, 12; the Mappings screen lists them"


def every_worded_message() -> list[object]:
    """Each message fin.wording builds, with sample arguments: a new one is walked without listing
    it here."""
    samples = {"what": "queries", "count": 2, "exit_code": 1, "ledger_id": 3}
    made: list[object] = []
    for name, function in vars(wording).items():
        if name.startswith("_") or not callable(function) or function in (
            wording.Worded, wording.on_screen, wording.joined, wording.coded, wording.cut,
            wording.said,
        ):  # fmt: skip
            continue
        if getattr(function, "__module__", "") != wording.__name__:
            continue
        parameters = inspect.signature(function).parameters
        whats = wording.LISTS if "what" in parameters else [None]
        for what in whats:
            given = {p: samples.get(p, "acme") for p in parameters}
            if what is not None:
                given["what"] = what
            made.append(function(**given))
    return made


def test_every_message_in_both_wordings_names_no_command_on_a_screen() -> None:
    made = every_worded_message()

    assert len(made) >= 30
    assert all(isinstance(message, wording.Worded) for message in made)
    assert [on_screen(m) for m in made if CLI_TEXT.search(on_screen(m))] == []

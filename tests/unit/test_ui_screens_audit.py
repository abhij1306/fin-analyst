"""The screens audit (2026-12-01, UI-1 to UI-25): the screens are in a sidebar, a refusal and a
disabled button say why, a missing token is a page, no screen text prints a command, the Home screen
counts what waits on Mappings under the company's name, a held document is named on Statements, a
screen opened without a company uses the last one or asks, a company is deleted on Settings, and
the reconciliations run from the Differences screen. Needs the ui extra; skipped without it."""

import html
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient

from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence import gates
from fin.paths import backups_dir, company_db_path
from fin.ui import views
from fin.ui.format import linked
from fin.ui.server import create_app
from fin.validate.not_run import needs_figure, needs_lines
from fin.wording import narrative_next, on_screen
from tests.engagement_root import engagement_root, with_proposal
from tests.unit.test_ui_refusals_wording import CLI_TEXT, shown

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
UI = Path(__file__).parents[2] / "src/fin/ui"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDECODE", "1")
    root = engagement_root(tmp_path)
    ensure_database(company_db_path(root, "aaa"), "company")
    return root


def browser(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


@pytest.fixture
def client(root: Path) -> TestClient:
    return browser(root)


def post(client: TestClient, path: str, **data: str) -> str:
    return client.post(path, data=data, headers=ORIGIN).text


def text(page: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def test_the_navigation_is_basecoats_sidebar_with_no_top_bar() -> None:
    base = (UI / "templates/base.html").read_text(encoding="utf-8")
    css = (UI / "static/app.css").read_text(encoding="utf-8")

    assert '<aside class="sidebar" data-side="left"' in base
    assert '{% include "_tabs.html" %}' in base[base.index("<aside") : base.index("</aside>")]
    assert "topbar" not in base + css
    assert "topnav" not in base + css


def test_use_account_and_reject_sit_side_by_side(tmp_path: Path) -> None:
    page = browser(with_proposal(tmp_path)).get("/partials/mappings?company=acme").text
    css = (UI / "static/app.css").read_text(encoding="utf-8")

    [row] = re.findall(r'<td class="act"><div class="actions">(.*?)</div></td>', page, re.S)
    assert row.index(">Confirm</button>") < row.index(">Use account</button>")
    assert row.index(">Use account</button>") < row.index(">Reject</button>")
    assert re.search(r"\.actions[^{]*\{[^}]*display: flex", css)


def test_a_gate_says_what_it_unlocks_in_the_words_of_the_screen(client: TestClient) -> None:
    for gate in gates.GATES:
        assert not CLI_TEXT.search(views.unlocks(gate.unlocks)), gate.name

    page = text(client.get("/partials/gates?company=acme").text)
    assert "Unlocks: approving G2." in page
    assert "Unlocks: Accept and Reject on a proposed adjustment (Queries screen)." in page
    assert "Unlocks: Close the engagement (Engagement screen)." in page


def a_gate(name: str, state: str, failing: list[object]) -> dict[str, object]:
    lines = [{"ok": False, "text": line} for line in failing]
    return {"gate": name, "title": name.lower(), "state": state, "reason": None, "checklist": lines}


def test_a_gate_is_not_ready_before_the_gate_before_it_or_with_a_failing_line() -> None:
    listed = [a_gate("G1", "open", []), a_gate("G2", "open", ["x (`fin query list acme`)"])]

    assert gates.not_ready(listed, "G1", "acme") is None
    assert "cannot be approved before gate G1 (g1), which is open" in gates.not_ready(
        listed, "G2", "acme"
    )
    listed[0]["state"] = "approved"
    refusal = gates.not_ready(listed, "G2", "acme")
    assert refusal is not None
    assert "its checklist fails: x" in refusal
    assert not CLI_TEXT.search(on_screen(refusal))
    assert gates.unmet(listed, "G2") == "gate G2 (g2) approved; it is open"
    assert gates.unmet(listed, "G1") is None


def a_trial_balance_with_no_vouchers(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'trial_balance', 'tb-FY25.xlsx', 'sha-t', 'x', 'FY25', "
            "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'tally', 'loaded', 'r0', now())"
        )


def test_the_gates_screen_disables_approve_with_the_reason_and_e802_keeps_screen_wording(
    client: TestClient, root: Path
) -> None:
    a_trial_balance_with_no_vouchers(root)

    page = client.get("/partials/gates?company=acme").text
    [alert] = shown(post(client, "/act", action="gate-approve", item="G1", company="acme"))

    refusal = "gate G1 (Ingestion) of acme cannot be approved; its checklist fails"
    bar = page.split('<header class="titlebar">')[1].split("</header>")[0]
    assert f'<button type="button" class="btn" disabled title="{refusal}' in bar
    assert ">Approve G1</button>" in bar
    assert 'value="gate-approve"' not in page
    for gate, reason in (("G1", "Open: 3 checks fail."), ("G2", "Open: needs G1 approved.")):
        panel = page.split(f'id="gate-{gate}"')[1].split('role="tabpanel"')[0]
        assert f'<p class="strip">{reason} Unlocks: ' in panel
    assert alert.startswith("Not done: E802 gate G1")
    assert "on the Files screen" in alert
    assert not CLI_TEXT.search(alert)


def a_proposed_adjustment(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
            "revenue_effect, cost_effect, description, source_ref, status, created_run_id, "
            "created_at, status_run_id, status_at) VALUES (1, 'FY25', 'standalone', 'one_off', "
            "'both', 100, 100, 0, 'Insurance claim', 'tb.xlsx Sheet1!B4', 'proposed', 'r0', ?, "
            "'r0', ?)",
            [utcnow(), utcnow()],
        )


def test_accept_and_reject_are_disabled_naming_gate_g2_while_it_is_not_approved(
    client: TestClient, root: Path
) -> None:
    a_proposed_adjustment(root)

    page = client.get("/partials/queries?company=acme").text

    assert "disabled>Accept</button>" in page
    assert 'name="action" value="adjust-accept"' not in page
    assert "needs gate G2 (Reconciliation) approved; gate G1 (Ingestion) before it is" in text(page)
    assert "/gates?company=acme#gate-G2" in page


def test_a_screen_shows_no_command_where_the_cli_prints_one() -> None:
    assert on_screen("3 ledgers wait for an account (`fin map ledgers acme`)") == (
        "3 ledgers wait for an account"
    )
    needs = [needs_figure(["cash"], ("FY24", "standalone")), needs_lines(2, "cash", ("FY24", "x"))]
    assert [on_screen(n) for n in needs] == [
        "confirm a cash figure for FY24 standalone: map its line on the Mappings screen, or "
        "state it",
        "confirm an account for the 2 cash line(s) of FY24 x on the Mappings screen",
    ]
    step = narrative_next("uv run fin report acme", "/report", "health", "{{metric:x:FY25}}")
    assert "`uv run fin report acme` again" in step
    assert on_screen(step).startswith("Press Write the health narrative in chat on the Reports")
    reports = (UI / "templates/_reports.html").read_text(encoding="utf-8")
    assert "(fin report" not in reports


def test_a_job_result_links_the_file_it_wrote() -> None:
    line = linked("wrote exports/acme/databook/r1/databook.xlsx", "acme")
    other = linked("rendered reports/beta/health.html", "acme")

    assert '<a href="/report-file?company=acme&amp;name=databook/r1/databook.xlsx">' in line
    assert "<a " not in other


def test_home_lists_what_waits_on_mappings_under_the_company_name(
    client: TestClient, root: Path
) -> None:
    post(client, "/company", code="beta", name="Beta Industries Ltd")
    with connect(company_db_path(root, "beta"), write=True) as con:
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, statement, run_id, changed_at) "
            "VALUES ('Rent', 'proposed', 'rent', 'profit_and_loss', 'r0', now())"
        )

    page = text(client.get("/partials/home?company=beta").text)

    assert page.startswith("Beta Industries Ltd")
    assert "1 Tally ledgers to review Open Mappings" in page


def test_statements_with_a_held_document_name_it_and_link_its_findings(
    client: TestClient, root: Path
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at) VALUES ('fy25.xlsx', 's', 1, 'FY25', "
            "'standalone', 'held', 'x', 'r0', now())"
        )

    page = client.get("/partials/statements?company=acme").text

    assert "fy25.xlsx · 0 open findings" in text(page)
    assert "/files?company=acme#filed-findings" in page


def test_a_screen_without_a_company_uses_the_last_one_or_asks(root: Path) -> None:
    first, fresh = browser(root), browser(root)

    first.get("/files?company=aaa")
    again = first.get("/files").text
    asked = fresh.get("/files").text

    assert '<option value="aaa" selected>' in again
    assert "Choose a company" in asked
    assert '<option value="acme" selected>' not in asked


def test_a_company_is_deleted_on_settings_only_with_its_name_typed(
    client: TestClient, root: Path
) -> None:
    assert 'hx-post="/company/delete"' in client.get("/settings?company=aaa").text

    [refused] = shown(post(client, "/company/delete", company="aaa", name="aab"))
    assert refused.startswith("Not done: E701 the name typed does not match; nothing deleted")
    assert company_db_path(root, "aaa").is_file()

    [done] = shown(post(client, "/company/delete", company="aaa", name="aaa"))
    assert done.startswith("Done deleted aaa: 1 paths removed everything was backed up to backups/")
    assert not company_db_path(root, "aaa").is_file()
    assert any(backups_dir(root).rglob("aaa.duckdb"))


def test_the_differences_screen_runs_the_reconciliations_as_a_job(
    client: TestClient, root: Path
) -> None:
    from tests.unit.test_ui_refusals_wording import ended

    page = client.get("/partials/differences?company=acme").text
    post(client, "/job", action="reconcile", company="acme")
    job = ended(root, "acme")

    assert 'name="action" value="reconcile"' in page
    assert job["action"] == "reconcile"
    assert job["run_id"]
    assert [line for line in job["lines"] if CLI_TEXT.search(line)] == []

"""UI-3 and UI-8 of the final audit: a screen or a decision of `fin ui` opens each database once
per request and makes no full schema check of a database that is current; a decision does not
rebuild the shared analytics (the dashboard does, when it is opened); a bulk press decides every
row it names, each recorded on its own under one run; a press waits for a reader of the same
file, and a refusal scrolls to where it shows. Counts calls, never wall time. Needs the ui extra;
skipped without it."""

import shutil
from collections import Counter
from pathlib import Path

import duckdb
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient

from fin.db import conn, schema
from fin.db.conn import connect, held_reads, utcnow
from fin.paths import analytics_db_path, audit_db_path, company_db_path
from fin.ui import action_routes, screens
from fin.ui.server import create_app
from tests.engagement_root import with_proposal

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return with_proposal(tmp_path_factory.mktemp("built"))


@pytest.fixture
def root(built: Path, tmp_path: Path) -> Path:
    """A copy of the folder built once: making one takes most of a test's time."""
    return Path(shutil.copytree(built, tmp_path / "data"))


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def act(client: TestClient, action: str, item: str) -> str:
    data = {"company": "acme", "action": action, "item": item}
    response = client.post("/act", data=data, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.text


def opens(root: Path) -> int:
    return conn.OPENS[str(company_db_path(root, "acme").resolve())]


def test_held_reads_open_a_database_once_for_every_read_in_the_block(root: Path) -> None:
    path = company_db_path(root, "acme")
    before = opens(root)
    for _ in range(3):
        with connect(path) as con:
            con.execute("SELECT 1").fetchall()
    assert opens(root) - before == 3
    before = opens(root)
    with held_reads():
        for _ in range(3):
            with connect(path) as con:
                con.execute("SELECT 1").fetchall()
        with connect(path, write=True) as con:
            con.execute("SELECT 1").fetchall()
        with connect(path) as con:
            con.execute("SELECT 1").fetchall()
    assert opens(root) - before == 3


def test_a_failed_hold_closes_the_read_it_came_with(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lock on the held open (E501) leaves no connection open: a write opens right after."""
    path = company_db_path(root, "acme")

    def locked(*args: object) -> None:
        raise conn.DatabaseLocked("held")

    monkeypatch.setattr(conn, "_hold", locked)
    with pytest.raises(conn.DatabaseLocked), held_reads(), connect(path):
        pass
    assert conn._open_now[str(path.resolve())] == 0
    monkeypatch.undo()
    with connect(path, write=True, retry=conn.LockRetry(attempts=1)) as con:
        con.execute("SELECT 1").fetchall()


def watch_shapes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each table shape check of a database file (the in-memory database of the expected shape is
    made once per process)."""
    seen: list[str] = []
    real = schema.shape

    def watched(con: duckdb.DuckDBPyConnection) -> frozenset[tuple[str, str | None]]:
        [(file,)] = con.execute(
            "SELECT path FROM duckdb_databases() WHERE database_name = current_database()"
        ).fetchall()
        if file is not None:
            seen.append(str(file))
        return real(con)

    monkeypatch.setattr(schema, "shape", watched)
    return seen


def test_a_screen_opens_the_company_database_once_and_checks_no_shape_again(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.get("/mappings?company=acme")
    shapes = watch_shapes(monkeypatch)
    before = opens(root)
    page = client.get("/mappings?company=acme")
    assert page.status_code == 200
    assert opens(root) - before == 1
    assert shapes == []


def test_a_decision_rebuilds_no_shared_analytics_and_checks_each_shape_once(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database is checked again only after a write changed it, never once per query: its table
    checks are at most one more than the writes to it in the press."""
    client.get("/mappings?company=acme")
    shapes = watch_shapes(monkeypatch)
    writes = Counter(conn._writes)
    assert "Done" in act(client, "mapping-confirm", "1")
    written = Counter(conn._writes) - writes
    checked = Counter(str(Path(file).resolve()) for file in shapes)
    assert checked
    for file, count in checked.items():
        assert count <= written[file] + 1, (file, count, written[file])
    assert not analytics_db_path(root).exists()


def test_a_decision_writes_the_audit_database_once_when_it_ends(
    client: TestClient, root: Path
) -> None:
    """The run's start row, its events and its end row reach the audit database in one write,
    after the decision; the JSONL file has had each as it was made."""
    client.get("/mappings?company=acme")
    writes = Counter(conn._writes)
    assert "Done" in act(client, "mapping-confirm", "1")
    written = Counter(conn._writes) - writes
    assert written[str(audit_db_path(root).resolve())] == 1
    with connect(audit_db_path(root)) as con:
        rows = con.execute(
            "SELECT record FROM runs WHERE command = 'review confirm' ORDER BY record DESC"
        ).fetchall()
    assert rows[-2:] == [("start",), ("end",)]


def test_a_press_waits_for_readers_and_a_refusal_scrolls_to_its_outcome(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []
    real = action_routes.actions.decide

    def watched(*args: object) -> object:
        seen.append(conn._retry.get())
        return real(*args)

    monkeypatch.setattr(action_routes.actions, "decide", watched)
    response = client.post(
        "/act", data={"company": "acme", "action": "query-approve", "item": "99"}, headers=ORIGIN
    )
    assert seen == [conn.JOB_RETRY]
    assert "E8" in response.text
    assert response.headers["HX-Reswap"] == action_routes.REFUSED_SWAP
    done = client.post(
        "/act", data={"company": "acme", "action": "mapping-confirm", "item": "1"}, headers=ORIGIN
    )
    assert "HX-Reswap" not in done.headers


def proposed_ledgers(root: Path) -> None:
    rows = [("Sales A", "revenue", 0.9), ("Sales B", "revenue", 0.95), ("Misc", "revenue", 0.4)]
    with connect(company_db_path(root, "acme"), write=True) as con:
        for ledger, account, confidence in rows:
            con.execute(
                "INSERT INTO ledger_accounts (ledger, status, account, statement, confidence, "
                "reason, run_id, changed_at) VALUES (?, 'proposed', ?, 'profit_and_loss', ?, "
                "'by name', 'r0', ?)",
                [ledger, account, confidence, utcnow()],
            )


def test_a_bulk_confirm_takes_the_proposals_at_the_bulk_confidence_each_recorded(
    client: TestClient, root: Path
) -> None:
    proposed_ledgers(root)
    page = client.get("/mappings?company=acme").text
    assert "Confirm the 2 proposals at 0.8 or above" in page
    assert 'name="item" value="1,2"' in page
    assert "Done" in act(client, "review-confirm-ledgers", "1,2")
    with connect(company_db_path(root, "acme")) as con:
        statuses = con.execute("SELECT status FROM ledger_accounts ORDER BY ledger_id").fetchall()
    assert statuses == [("confirmed",), ("confirmed",), ("proposed",)]
    with connect(audit_db_path(root)) as con:
        decided = con.execute(
            "SELECT raw_label, actor, run_id FROM mapping_decisions WHERE scope = 'ledger' "
            "ORDER BY raw_label"
        ).fetchall()
    assert [(label, actor) for label, actor, _ in decided] == [
        ("Sales A", "user"),
        ("Sales B", "user"),
    ]
    assert len({run_id for _, _, run_id in decided}) == 1


def test_the_data_room_plan_and_held_findings_offer_one_press_for_all_shown(
    client: TestClient, root: Path
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        for n in (1, 2):
            con.execute(
                "INSERT INTO dataroom_files (sha256, folder, path, location, kind, profile, "
                "period, duplicates, approved, run_id, scanned_at) VALUES (?, 'f', ?, ?, "
                "'trial_balance', NULL, 'FY25', [], false, 'r0', ?)",
                [f"s{n}", f"tb{n}.xlsx", f"f/tb{n}.xlsx", utcnow()],
            )
    page = client.get("/files?company=acme").text
    assert "Approve all shown (2)" in page
    assert "Done" in act(client, "dataroom-approve", "1,2")
    with connect(company_db_path(root, "acme")) as con:
        approved = con.execute("SELECT approved FROM dataroom_files ORDER BY file_id").fetchall()
    assert approved == [(True,), (True,)]
    assert "Approve all shown" not in client.get("/files?company=acme").text


def test_save_all_as_is_is_offered_per_document_with_two_or_more_open_findings() -> None:
    def finding(fid: int, doc: int, name: str, status: str = "open") -> dict[str, object]:
        return {
            "status": status,
            "doc_id": doc,
            "file_id": None,
            "file_name": name,
            "finding_id": fid,
        }

    findings = [
        finding(1, 1, "a.xlsx"),
        finding(2, 1, "a.xlsx"),
        finding(3, 1, "a.xlsx", "accepted"),
        finding(4, 2, "b.pdf"),
    ]
    assert screens._open_by_document(findings) == [{"file": "a.xlsx", "ids": [1, 2]}]
    two_versions = [*findings, finding(5, 3, "a.xlsx"), finding(6, 3, "a.xlsx")]
    assert screens._open_by_document(two_versions) == [
        {"file": "a.xlsx (doc_id 1)", "ids": [1, 2]},
        {"file": "a.xlsx (doc_id 3)", "ids": [5, 6]},
    ]
    assert screens.LOADERS["files"] is screens.files
    assert action_routes.actions.ACTIONS["finding-accept"].many

"""The jobs on the screen (fin.services.jobs, SPEC-02 PR 3): a job is shown again after a reload,
one a stopped server left running is shown as interrupted, and starting one needs this server's
origin."""

from pathlib import Path

import pytest

from tests.ui_client import ORIGIN, browser  # isort: skip
from fin.db.conn import connect
from fin.paths import audit_db_path
from fin.services.jobs import list_jobs
from tests.engagement_root import engagement_root
from tests.unit.test_jobs import add_job, settled, wait_for


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def test_an_export_job_is_shown_again_after_a_reload(root: Path) -> None:
    client = browser(root)
    started = client.post(
        "/job",
        data={"action": "export", "company": "acme"},
        headers=ORIGIN,
    )
    assert started.status_code == 200
    assert 'id="jobs"' in started.text
    [job] = wait_for(root, settled)
    assert job["state"] in ("done", "refused")
    assert job["run_id"]
    page = client.get("/reports?company=acme").text
    assert "Export to Excel" in page
    assert job["run_id"] in page
    assert f">{job['state']}<" in page
    with connect(audit_db_path(root)) as con:
        [(args,)] = con.execute(
            "SELECT args FROM runs WHERE run_id = ? AND record = 'end'", [job["run_id"]]
        ).fetchall()
    assert '"actor": "user"' in args


def test_a_job_the_last_server_left_running_is_shown_as_interrupted(root: Path) -> None:
    add_job(root, "running")
    page = browser(root).get("/partials/jobs?company=acme").text
    assert ">interrupted<" in page
    assert "The server stopped before it ended" in page
    assert "every 1s" not in page


def test_starting_a_job_needs_this_servers_origin(root: Path) -> None:
    response = browser(root).post("/job", data={"action": "export", "company": "acme"})
    assert response.status_code == 403
    assert list_jobs(root, "acme") == []

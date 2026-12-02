"""What the web UI tests (tests/unit/test_ui_*.py) share: a browser on `fin ui`'s app over a data
folder, signed in with the token cookie, the form posts it sends, the jobs it waits for and the text
a user reads on a page. Importing it skips the test module where the `ui` extra is not installed,
so a test module imports it first, on an `# isort: skip` line, before anything that needs the extra.
The `client` fixture in tests/conftest.py is `browser(root)`."""

import html
import re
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
from httpx import Response

from fin.services.jobs import list_jobs
from fin.ui.server import create_app

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}
FAKE = [sys.executable, str(Path(__file__).parent / "fake_claude.py")]
"""A `claude` command that runs tests/fake_claude.py: no login, no network."""
ALERT = re.compile(r'<div class="alert"[^>]*>(.*?)</div>', re.DOTALL)


def browser(
    root: Path,
    claude: list[str] | None = None,
    *,
    signed_in: bool = True,
    follow_redirects: bool = False,
) -> TestClient:
    """A browser on the app for `root`, signed in (it opened the token link) unless told not to."""
    client = TestClient(
        create_app(root, TOKEN, PORT, claude),
        base_url=f"http://{HOST}",
        follow_redirects=follow_redirects,
    )
    if signed_in:
        client.get(f"/?token={TOKEN}")
    return client


def post(client: TestClient, path: str, **data: str) -> str:
    """The page a form post from this server's origin answers, whatever its status."""
    return client.post(path, data=data, headers=ORIGIN).text


def submit(client: TestClient, path: str, **data: str) -> str:
    """The page a form post for company acme (unless `company` is given) answers; must be 200."""
    response = client.post(path, data={"company": "acme", **data}, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return response.text


def act(
    client: TestClient, action: str, item: str, reason: str = "", company: str = "acme"
) -> Response:
    """The answer to a decision button: `action` on `item` of `company`."""
    data = {"action": action, "company": company, "item": item, "reason": reason}
    return client.post("/act", data=data, headers=ORIGIN)


def text(page: str) -> str:
    """The page's text as the user reads it: no tags, entities decoded, spaces collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def shown(page: str) -> list[str]:
    """The text of each alert on the page, as the user reads it."""
    return [text(alert) for alert in ALERT.findall(page)]


def settled(root: Path, company: str) -> list[dict[str, Any]]:
    """The company's jobs once none is queued or running; fails after two minutes."""
    for _ in range(240):
        time.sleep(0.5)
        jobs = list_jobs(root, company)
        if jobs and all(j["state"] not in ("queued", "running") for j in jobs):
            return jobs
    raise AssertionError(f"jobs did not end: {list_jobs(root, company)}")


def latest_job(root: Path, company: str) -> dict[str, Any]:
    """The company's latest job once it ended; fails after two minutes."""
    for _ in range(240):
        time.sleep(0.5)
        jobs = list_jobs(root, company)
        if jobs and jobs[0]["state"] not in ("queued", "running"):
            return jobs[0]
    raise AssertionError(f"the job did not end: {list_jobs(root, company)}")

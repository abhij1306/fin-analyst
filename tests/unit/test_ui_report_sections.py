"""The Reports screen shows the health report's sections and the template each report is built
from (SPEC-23 row 6). Needs the `ui` extra (CI's ui job syncs it); skipped without it."""

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.actor import USER
from fin.config import DEFAULT_CONFIG_TOML
from fin.data_templates import rows
from fin.db.schema import ensure_database
from fin.paths import audit_db_path
from fin.ui.server import create_app
from tests.unit.question_fixtures import make_root

pytestmark = pytest.mark.timeout(240)

TOKEN = "t0ken"
PORT = 8765
ORIGIN = {"Origin": f"http://127.0.0.1:{PORT}"}


def test_the_reports_screen_shows_the_sections_and_the_template_in_use(data_root: Path) -> None:
    root = make_root(data_root, "acme")
    ensure_database(audit_db_path(root), "audit")
    (root / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    own = root / "templates" / "report" / "fdd.qmd"
    own.parent.mkdir(parents=True)
    own.write_text("{{title}}\n", encoding="utf-8")
    folder = root / "reports" / "acme" / "standalone"
    folder.mkdir(parents=True)
    (folder / "narrative.md").write_text("## Summary\n\nText.\n\n## Site visits\n\nText.\n")
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://127.0.0.1:{PORT}")
    client.get(f"/?token={TOKEN}")

    page = client.get("/partials/reports?company=acme").text

    assert "Health report sections" in page and "Templates in use" in page
    assert "Site visits" in page and "narrative&#39;s own" in page
    assert str(own) in page and "data folder" in page and "shipped" in page
    assert "E606" in page and 'value="template-confirm"' in page

    act = {"company": "acme", "action": "template-confirm", "item": "fdd"}
    done = client.post("/act", data=act, headers=ORIGIN)
    refused = client.post("/act", data=act | {"item": "nothing"}, headers=ORIGIN)

    assert done.status_code == 200 and "template fdd confirmed" in done.text
    assert [(r["status"], r["actor"]) for r in rows(root, "fdd")] == [("confirmed", USER)]
    assert "E008" in refused.text

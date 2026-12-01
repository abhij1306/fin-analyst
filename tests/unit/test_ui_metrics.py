"""The Metrics screen (SPEC-23 row 3): it lists proposed metrics with their values, its Confirm
and Add pass actor `user`, a refusal shows its code, and Home counts the proposed metrics. Needs
the `ui` extra (CI's ui job syncs it); skipped without it."""

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.actor import CLAUDE, USER
from fin.audit.logger import Run
from fin.config import DEFAULT_CONFIG_TOML
from fin.db.schema import ensure_database
from fin.metrics.saved import list_metrics, propose
from fin.paths import audit_db_path
from fin.ui.server import create_app
from tests.unit.question_fixtures import copy_root, make_template

pytestmark = pytest.mark.timeout(240)
TOKEN = "t0ken"
PORT = 8766
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_template(tmp_path_factory)


@pytest.fixture
def setup(data_root: Path, template: Path) -> tuple[Path, TestClient]:
    root = copy_root(template, data_root)
    (root / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    ensure_database(audit_db_path(root), "audit")
    (root / "logs").mkdir(exist_ok=True)
    propose(Run("metric propose", {}, root), "cash_conv", "cfo / revenue", unit="ratio",
            label="Cash conversion", category="cash_flow", definition="Cash per revenue.",
            company="acme", actor=CLAUDE)  # fmt: skip
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://{HOST}")
    client.get(f"/?token={TOKEN}")
    return root, client


def test_the_screen_shows_a_proposal_and_home_counts_it(setup: tuple[Path, TestClient]) -> None:
    _, client = setup

    page = client.get("/metrics?company=acme")
    home = client.get("/?company=acme")

    assert page.status_code == 200
    assert "Cash conversion" in page.text
    assert 'name="action" value="confirm"' in page.text
    assert "1 proposed metrics to confirm or reject" in home.text
    shared = client.get("/metrics")
    assert shared.status_code == 200
    assert '<option value="times">times</option>' in shared.text
    assert "In use for acme" in shared.text


def test_confirm_and_add_are_the_users(setup: tuple[Path, TestClient]) -> None:
    root, client = setup

    confirmed = client.post(
        "/metrics",
        data={"action": "confirm", "company": "acme", "item": "cash_conv", "for": "acme"},
        headers=ORIGIN,
    )
    added = client.post(
        "/metrics",
        data={"action": "add", "company": "acme", "scope": "company", "name": "debtor_days",
              "formula": "trade_receivables * 365 / revenue", "unit": "days",
              "label": "Debtor days", "category": "efficiency", "definition": "Days."},
        headers=ORIGIN,
    )  # fmt: skip
    refused = client.post(
        "/metrics",
        data={"action": "reject", "company": "acme", "item": "cash_conv", "for": "acme"},
        headers=ORIGIN,
    )  # fmt: skip

    assert confirmed.status_code == added.status_code == 200
    shown = {
        m["metric"]: (m["status"], m["actor"], m["on_request"]) for m in list_metrics(root, "acme")
    }
    assert shown == {
        "cash_conv": ("confirmed", USER, False),
        "debtor_days": ("confirmed", USER, False),
    }
    assert "E509" in refused.text

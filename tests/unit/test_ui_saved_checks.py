"""Saved checks on the Forensic and Differences screens (SPEC-23 row 5): a proposal shows with what
it returned and Confirm and Reject; Confirm from the screen confirms it as the user; the
Differences screen lists compare checks only. Needs the `ui` extra; skipped without it."""

import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.actor import CLAUDE
from fin.audit.logger import Run
from fin.checks import list_checks, propose
from fin.ui.server import create_app
from tests.unit import forensic_mock as fm

pytestmark = pytest.mark.timeout(240)
TOKEN = "t0ken"
PORT = 8767
HOST = f"127.0.0.1:{PORT}"
CO = fm.COMPANY
SQL = (
    "SELECT s.period, e.file_id, e.sheet, e.\"row\", 'a large debit' AS description, "
    "e.debit AS amount FROM ledger_entries e JOIN source_files s USING (file_id) "
    "WHERE e.debit > 0 ORDER BY e.debit DESC LIMIT 2"
)


@pytest.fixture(scope="module")
def setup(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, TestClient]:
    root = fm.build(tmp_path_factory.mktemp("ui_checks") / "data", ("FY25",))
    propose(Run("check", {}, root), CO, "large_debits", form="flags",
            definition="The largest debits", sql=SQL, left=None, right=None, key=None,
            tolerance=None, every_company=False, actor=CLAUDE)  # fmt: skip
    side = (
        "SELECT s.period, e.ledger, sum(e.{0}) AS amount FROM ledger_entries e "
        "JOIN source_files s USING (file_id) WHERE s.period = 'FY25' GROUP BY ALL"
    )
    propose(Run("check", {}, root), CO, "debits_vs_credits", form="compare",
            definition="Debits against credits", sql=None, left=side.format("debit"),
            right=side.format("credit"), key="ledger", tolerance="0", every_company=False,
            actor=CLAUDE)  # fmt: skip
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://{HOST}")
    client.get(f"/?token={TOKEN}")
    return root, client


def state_of(name: str, page: str) -> str:
    row = rf'<code>check:{name}</code></td><td><span class="badge"[^>]*>([^<]+)<'
    [state] = re.findall(row, page)
    return state


def test_a_proposal_is_shown_and_confirmed_on_the_forensic_screen(
    setup: tuple[Path, TestClient],
) -> None:
    root, client = setup
    page = client.get(f"/forensic?company={CO}")

    assert page.status_code == 200
    assert "check:large_debits" in page.text
    assert state_of("large_debits", page.text) == "proposed"
    assert "fin check" not in page.text
    differences = client.get(f"/differences?company={CO}")
    assert "check:large_debits" not in differences.text
    assert "check:debits_vs_credits" in differences.text

    done = client.post(
        "/checks",
        data={"company": CO, "op": "confirm", "item": "large_debits", "screen": "forensic"},
        headers={"Origin": f"http://{HOST}"},
    )

    assert done.status_code == 200
    assert state_of("large_debits", done.text) == "in use"
    found = {c["name"]: c for c in list_checks(root, CO)}
    confirmed = found["large_debits"]
    assert (confirmed["status"], confirmed["actor"]) == ("confirmed", "user")
    assert found["debits_vs_credits"]["status"] == "proposed"

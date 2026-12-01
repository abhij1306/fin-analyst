"""Saved checks on the Forensic and Differences screens (SPEC-23 row 5): a proposal shows with what
it returned and Confirm and Reject; Confirm from the screen confirms it as the user; the
Differences screen lists compare checks only. Needs the `ui` extra; skipped without it."""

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
    client = TestClient(create_app(root, TOKEN, PORT), base_url=f"http://{HOST}")
    client.get(f"/?token={TOKEN}")
    return root, client


def test_a_proposal_is_shown_and_confirmed_on_the_forensic_screen(
    setup: tuple[Path, TestClient],
) -> None:
    root, client = setup
    page = client.get(f"/forensic?company={CO}")

    assert page.status_code == 200
    assert "check:large_debits" in page.text
    assert "Proposed, waiting for you" in page.text
    assert "fin check" not in page.text
    differences = client.get(f"/differences?company={CO}")
    assert "check:large_debits" not in differences.text

    done = client.post(
        "/checks",
        data={"company": CO, "op": "confirm", "item": "large_debits", "screen": "forensic"},
        headers={"Origin": f"http://{HOST}"},
    )

    assert done.status_code == 200
    assert "In use" in done.text
    [check] = list_checks(root, CO)
    assert (check["status"], check["actor"]) == ("confirmed", "user")

"""The Differences screen (SPEC-15 PR 3): the tree from headline to invoice with explained and
unexplained amounts in the display unit, the over-the-threshold filter, a query's status on its
rows, and the hand-off of ticked rows to the assistant's chat. Needs the `ui` extra (CI's ui job
syncs it); skipped without it."""

import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from fin.ui.server import create_app
from tests.unit.test_discrepancies import make_root, reconcile, rows
from tests.unit.test_reconcile_d4 import template  # noqa: F401

TOKEN = "t0ken"
PORT = 8765


@pytest.fixture(scope="module")
def setup(template: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, TestClient]:  # noqa: F811
    root = make_root(template, tmp_path_factory.mktemp("ui_differences"))
    reconcile(root)
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://127.0.0.1:{PORT}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return root, client


def item(root: Path, level: str, key: str) -> int:
    [found] = [r["item_id"] for r in rows(root) if (r["level"], r["key"]) == (level, key)]
    return found


def row_cells(text: str, row_id: str) -> list[str]:
    row = text.split(f'<td class="num">{row_id}</td>', 1)[1].split("</tr>", 1)[0]
    return [re.sub(r"<[^>]+>", "", cell).strip() for cell in row.split("<td")[1:]]


def test_the_grid_runs_from_the_headline_to_the_invoice(setup: tuple[Path, TestClient]) -> None:
    root, client = setup
    page = client.get("/differences?company=acme")

    assert page.status_code == 200
    assert 'id="tab-differences"' in page.text
    headline = item(root, "headline", "revenue")
    cells = [c.split(">", 1)[-1] for c in row_cells(page.text, headline)]
    assert cells[:9] == [
        "headline", "FY25", "revenue difference", "trial balance", "0.8", "statements", "1.0",
        "(0.2)", "(0.5)",
    ]  # fmt: skip
    assert cells[9].startswith("over the threshold")
    below = page.text.split(f'<td class="num">{headline}</td>', 1)[1]
    assert below.index("CUST-0001") < below.index("INV-2003")
    assert '<td data-depth="1">' in below
    assert re.search(r'name="item" value="(\d+)"', page.text) is not None


def test_the_over_threshold_filter_and_the_unit_picker(setup: tuple[Path, TestClient]) -> None:
    root, client = setup
    text = client.get("/partials/differences?company=acme&over=1&unit=lakhs").text

    assert "INR lakh" in text
    assert "INV-2003" in text
    assert "INV-2005" not in text
    assert f'<td class="num">{item(root, "headline", "other_expenses")}</td>' not in text
    every = client.get("/partials/differences?company=acme").text
    assert every.count('<tr><td class="act">') == len(rows(root))
    shown = re.search(r'"differences-list"[^>]*>Differences<span class="muted">(\d+)<', text)
    assert shown is not None
    assert int(shown.group(1)) == text.count('<tr><td class="act">')


def test_ticked_rows_open_the_chat_with_a_request_to_draft_one_query(
    setup: tuple[Path, TestClient],
) -> None:
    root, client = setup
    ids = [item(root, "transaction", k) for k in ("INV-2003", "INV-2004")]
    answer = client.get(
        "/partials/differences-ask", params={"company": "acme", "item": [str(i) for i in ids]}
    )

    assert answer.status_code == 204
    location = json.loads(answer.headers["HX-Location"])
    assert (location["target"], location["swap"]) == ("#chat", "outerHTML")
    url = urlparse(location["path"])
    assert url.path == "/chat/panel"
    prefill = parse_qs(url.query)["prefill"][0]
    assert f"fin query raise acme --items {ids[0]},{ids[1]} --question" in prefill
    assert "Do not approve or send it" in prefill


def test_a_row_that_cannot_be_queried_is_refused(setup: tuple[Path, TestClient]) -> None:
    root, client = setup
    fx = item(root, "transaction", "INV-2005")
    refused = client.get("/partials/differences-ask", params={"company": "acme", "item": [str(fx)]})
    none = client.get("/partials/differences-ask", params={"company": "acme"})

    assert refused.status_code == 400
    assert f"E008: rows #{fx} cannot be queried" in refused.text
    assert none.status_code == 400

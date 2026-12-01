"""SPEC-05: the Mappings screen has every review kind the CLI has, a bulk confirm only for
proposals at confidence 0.8 or above, and a choice of account from the dictionary; Home lists the
checks that did not run with what would make them run. Needs the `ui` extra; skipped without it."""

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("jinja2")
pytest.importorskip("httpx")
pytest.importorskip("multipart")

from fastapi.testclient import TestClient

from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.paths import company_db_path, dictionary_db_path, review_dir
from fin.services.reviews import KINDS
from fin.ui.server import create_app
from tests.engagement_root import mapping_decisions, with_proposal

TOKEN = "t0ken"
PORT = 8765
HOST = f"127.0.0.1:{PORT}"
ORIGIN = {"Origin": f"http://{HOST}"}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return with_proposal(tmp_path)


@pytest.fixture
def client(root: Path) -> TestClient:
    client = TestClient(
        create_app(root, TOKEN, PORT), base_url=f"http://{HOST}", follow_redirects=False
    )
    client.get(f"/?token={TOKEN}")
    return client


def test_every_review_kind_the_cli_has_is_on_the_mappings_screen(client: TestClient) -> None:
    page = client.get("/partials/mappings?company=acme").text
    assert 'id="review-mappings"' in page
    for kind, spec in KINDS.items():
        assert f'<div role="tabpanel" id="review-{kind}"' in page
        tab = (
            rf'<button type="button" role="tab" id="t-review-{kind}"[^>]*>{re.escape(spec.title)}<'
        )
        assert re.search(tab, page), kind


WAITING = {
    "ledgers": "INSERT INTO ledger_accounts (ledger, group_name, status, account, statement, "
    "confidence, reason, run_id, changed_at) VALUES ('Sales A', 'Sales Accounts', 'proposed', "
    "'revenue', 'profit_and_loss', 0.9, 'by name', 'r0', ?)",
    "customers": "INSERT INTO customers (customer, status, sector, confidence, reason, run_id, "
    "changed_at) VALUES ('C-001', 'proposed', 'retail', 0.9, 'by name', 'r0', ?)",
    "products": "INSERT INTO product_classes (product, status, class, confidence, reason, run_id, "
    "changed_at) VALUES ('Licence', 'proposed', 'recurring', 0.9, 'by name', 'r0', ?)",
    "stock": "INSERT INTO stock_groups (stock_group, status, account, confidence, reason, run_id, "
    "changed_at) VALUES ('Raw material', 'proposed', 'inventories', 0.9, 'by name', 'r0', ?)",
    "merges": "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
    "changed_at) VALUES ('C-002', 'C-001', 'same GSTIN', 'proposed', 'r0', ?)",
    "groups": "INSERT INTO customer_groups (customer, group_token, status, confidence, reason, "
    "source, run_id, changed_at) VALUES ('C-001', 'G-01', 'proposed', 0.9, 'same owner', "
    "'register', 'r0', ?)",
    "tax": "INSERT INTO tax_ledgers (ledger, status, tax_class, confidence, reason, run_id, "
    "changed_at) VALUES ('Output CGST', 'proposed', 'gst_output', 0.9, 'by name', 'r0', ?)",
    "related": "INSERT INTO related_party_links (engagement_id, party, link_kind, target, status, "
    "confidence, reason, run_id, changed_at) SELECT engagement_id, 'Director A', 'ledger', "
    "'Loan from director', 'proposed', 0.9, 'by name', 'r0', ? FROM engagement",
    "netdebt": "INSERT INTO netdebt_classes (ledger, debt_class, status, reason, run_id, "
    "changed_at) VALUES ('Term loan', 'debt', 'proposed', 'by name', 'r0', ?)",
    "matches": "INSERT INTO match_proposals (engagement_id, bank_lines, invoice_lines, confidence, "
    "reason, status, run_id, changed_at) SELECT engagement_id, '[]', '[]', 0.9, 'same amount', "
    "'proposed', 'r0', ? FROM engagement",
}
MEASURE = (
    "INSERT INTO measures (measure, unit_of_measure, label, description, status, actor, "
    "on_request, run_id, created_at) VALUES ('seats', 'count', 'Seats', 'Licensed seats', "
    "'proposed', 'claude', false, 'r0', ?)"
)


def test_a_waiting_row_of_every_kind_reads_under_its_columns_and_as_its_line(
    client: TestClient, root: Path
) -> None:
    assert set(WAITING) | {"measures"} == set(KINDS)
    with connect(company_db_path(root, "acme"), write=True) as con:
        for insert in WAITING.values():
            con.execute(insert, [utcnow()])
    with connect(dictionary_db_path(root), write=True) as con:
        con.execute(MEASURE, [utcnow()])

    run = Run("review list", {"company": "acme"}, root)
    page = client.get("/partials/mappings?company=acme").text
    for kind, spec in KINDS.items():
        [row] = spec.waiting(run, "acme")
        assert spec.text(row), kind
        panel = page.split(f'<div role="tabpanel" id="review-{kind}"')[1]
        panel = panel.split('<div role="tabpanel"')[0]
        for column in spec.columns:
            assert f">{column.head}</th>" in panel, (kind, column.head)
            cell = rf">{re.escape(str(column.read(row)))}(</span>)?</td>"
            assert re.search(cell, panel), (kind, column.head)
        assert f'<span class="cut">{spec.reason(row)}</span></summary>' in panel, kind
        assert f'value="review-reject-{kind}"' in panel, kind


def test_the_bulk_confirm_takes_only_proposals_at_0_8_or_above(client: TestClient) -> None:
    page = client.get("/partials/mappings?company=acme").text
    assert "Confirm the 1 proposals at 0.8 or above" in page
    assert 'name="item" value="1"' in page
    assert 'list="accounts-balance_sheet"' in page
    assert '<datalist id="accounts-balance_sheet">' in page
    assert '<option value="trade_receivables">' in page


def test_the_bulk_confirm_takes_at_most_500_ids_the_ui_accepts(
    client: TestClient, root: Path
) -> None:
    items = [
        {
            "id": n,
            "status": "proposed",
            "statement": "balance_sheet",
            "section": "",
            "label": f"Debtors {n}",
            "facts": 0,
            "where": [],
            "account": "trade_receivables",
            "confidence": 0.9,
            "reason": "by name",
        }
        for n in range(1, 503)
    ]
    pending = {"company": "acme", "next_id": 503, "items": items}
    (review_dir(root, "acme") / "pending.json").write_text(json.dumps(pending), encoding="utf-8")
    page = client.get("/partials/mappings?company=acme").text
    assert "Confirm the 500 proposals at 0.8 or above" in page
    assert 'value="' + ",".join(str(n) for n in range(1, 501)) + '"' in page


def test_choosing_another_account_confirms_with_it(client: TestClient, root: Path) -> None:
    data = {"action": "mapping-confirm", "company": "acme", "item": "1", "choice": "inventories"}
    page = client.post("/act", data=data, headers=ORIGIN).text
    assert "#1 confirmed (company scope)" in page
    assert mapping_decisions(root) == [("edited", "user", False)]


def test_home_lists_the_checks_that_did_not_run_and_what_they_need(
    client: TestClient, root: Path
) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at, period_end) VALUES (1, 'ar.xlsx', 's', 1, "
            "'FY24', 'standalone', 'loaded', 'a', 'r', now(), DATE '2024-03-31')"
        )
        con.execute(
            "INSERT INTO checks_not_run VALUES (1, 'cash_flow', 'FY24', 'standalone', "
            "'no confirmed cash figure', 'confirm a cash figure for FY24 standalone', 'r')"
        )
    page = client.get("/partials/home?company=acme").text
    assert 'id="checks-not-run"' in page
    assert "no confirmed cash figure" in page
    assert "confirm a cash figure for FY24 standalone" in page

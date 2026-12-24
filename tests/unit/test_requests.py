"""The information request list (SPEC-22 item 14): loaded, partly and missing per item, the data
folder's list replacing fin's, the due date the user sets, the Excel export, and the refusals E884
and E806."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from fin.actor import USER
from fin.audit.errors import RequestItemInvalid
from fin.diligence import requests
from tests.helpers import run
from tests.request_fixtures import STUB, disclosure, execute, make_root, source
from tests.template_fixtures import confirmed_file


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_root(tmp_path_factory.mktemp("template"))


def items(root: Path) -> dict[str, dict]:
    return {r["item"]: r for r in requests.request_list(run(root), "acme")["items"]}


def test_each_item_is_loaded_partly_or_missing(root: Path) -> None:
    source(root, "trial_balance", "FY24", "tb24.xlsx")
    for period in ("FY24", "FY25", STUB):
        source(root, "ledger_vouchers", period, f"lv{period}.xlsx")
    disclosure(root, "tds_credit", "FY25", counterparty="CUST-0001", amount=1000, section="194J",
               quarter="Q1")  # fmt: skip
    disclosure(root, "guarantee", "FY24", amount=5)

    found = items(root)

    assert found["trial_balance"]["status"] == "partly"
    assert found["trial_balance"]["missing_periods"] == ["FY25", STUB]
    assert found["trial_balance"]["files"] == ["tb24.xlsx"]
    assert found["ledger_vouchers"]["status"] == "loaded"
    assert found["form_26as"]["status"] == "partly"
    assert found["form_26as"]["missing_periods"] == ["FY24"]
    assert found["notes_and_notices"]["missing_periods"] == ["FY25"]
    assert found["orderbook"]["periods"] == ["FY25"]
    assert found["bank_statements"]["status"] == "missing"
    assert found["tax_audit_report"]["status"] == "missing"


def test_only_audited_statements_count_as_received(root: Path) -> None:
    for year, basis in (("FY24", "provisional"), ("FY25", "audited"), ("FY24", None)):
        execute(
            root,
            "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
            "archive_path, run_id, ingested_at, basis) VALUES (?, ?, 1, ?, 'standalone', 'loaded', "
            "'x', 'r0', now(), ?)",
            [f"{year}-{basis}.pdf", f"{year}{basis}", year, basis],
        )

    statements = items(root)["audited_statements"]

    assert (statements["status"], statements["missing_periods"]) == ("partly", ["FY24"])
    assert statements["files"] == ["FY25-audited.pdf"]


def test_the_data_folders_list_replaces_fins(root: Path) -> None:
    body = '[gst_returns]\ntitle = "GSTR-1"\nkind = "gstr1"\nperiods = "latest"\npriority = "low"\n'
    confirmed_file(root, "data_pack", body)

    result = requests.request_list(run(root), "acme")

    assert "data folder" in result["list"]
    assert [r["item"] for r in result["items"]] == ["gst_returns"]


def test_a_list_that_cannot_be_used_is_e884(root: Path) -> None:
    confirmed_file(
        root, "data_pack", '[x]\ntitle = "X"\nkind = "mis"\nperiods = "all"\npriority = "high"\n'
    )

    fin_run = run(root)
    with pytest.raises(RequestItemInvalid, match="kind"):
        requests.request_list(fin_run, "acme")


def test_the_user_sets_a_due_date(root: Path) -> None:
    row = requests.set_item(run(root), "acme", "payroll", "2026-01-15", actor=USER)

    assert (row["due_date"].isoformat(), row["due_set_by"]) == ("2026-01-15", USER)
    assert "due 2026-01-15" in requests.format_item(row)
    assert items(root)["payroll"]["due_date"].isoformat() == "2026-01-15"
    requests.set_item(run(root), "acme", "payroll", "2026-02-01", actor=USER)
    assert execute(root, "SELECT count(*) FROM data_requests") == [(1,)]


@pytest.mark.parametrize(("item", "due", "message"), [
    ("payslips", "2026-01-15", "is not an item"),
    ("payroll", "15/01/2026", "is not a date"),
    ("payroll", "2026-W03-1", "is not a date"),
])  # fmt: skip
def test_set_refuses_an_unknown_item_or_date(root: Path, item: str, due: str, message: str) -> None:
    fin_run = run(root)
    with pytest.raises(RequestItemInvalid, match=message):
        requests.set_item(fin_run, "acme", item, due, actor=USER)
    assert execute(root, "SELECT count(*) FROM data_requests") == [(0,)]


def test_the_user_says_a_document_fin_does_not_load_was_received(root: Path) -> None:
    assert items(root)["customer_contracts"]["status"] == "missing"

    row = requests.set_item(run(root), "acme", "customer_contracts", received=True, actor=USER)
    requests.set_item(run(root), "acme", "customer_contracts", "2026-01-15", actor=USER)

    assert (row["status"], row["missing_periods"], row["due_date"]) == ("received", [], None)
    kept = items(root)["customer_contracts"]
    assert (kept["status"], kept["due_date"].isoformat()) == ("received", "2026-01-15")
    row = requests.set_item(run(root), "acme", "customer_contracts", received=False, actor=USER)
    assert row["status"] == "missing"
    fin_run = run(root)
    with pytest.raises(RequestItemInvalid, match="says itself what is received"):
        requests.set_item(fin_run, "acme", "payroll", received=True, actor=USER)


def test_the_register_of_the_year_before_the_first_is_asked_for(root: Path) -> None:
    item = items(root)["registers_year_before"]
    assert (item["periods"], item["status"]) == (["FY23"], "missing")


def test_a_file_stored_as_plain_tables_is_named_beside_its_item(root: Path) -> None:
    for n, name in enumerate(["Customer_contracts_2025.xlsx", "Trial Balance FY24.xlsx"], 1):
        execute(
            root,
            "INSERT INTO table_files (file_id, file_name, sha256, archive_path, run_id, loaded_at) "
            "VALUES (?, ?, ?, 'x', 'r0', now())",
            [n, name, str(n)],
        )

    found = items(root)

    for item, name in (
        ("customer_contracts", "Customer_contracts_2025.xlsx"),
        ("trial_balance", "Trial Balance FY24.xlsx"),
    ):
        assert (found[item]["status"], found[item]["tables"]) == ("as plain tables", [name])
        assert found[item]["missing_periods"] == found[item]["periods"]
    assert found["bank_statements"]["tables"] == []


def test_export_writes_the_list_for_the_user_to_send(root: Path) -> None:
    source(root, "payroll", "FY25", "=payroll.xlsx")
    r = run(root)

    path = requests.export(r, "acme")

    assert path == root / "exports" / "acme" / r.run_id / "requests.xlsx"
    sheet = load_workbook(path)["Requests"]
    rows = list(sheet.iter_rows())
    assert [c.value for c in rows[2][:4]] == ["Item", "What to send", "Priority", "Status"]
    payroll = next(row for row in rows if row[0].value == "payroll")
    assert payroll[3].value == "partly"
    assert (payroll[7].value, payroll[7].data_type) == ("=payroll.xlsx", "s")


def test_an_order_book_of_another_period_says_which_one_is_wanted(root: Path) -> None:
    source(root, "orderbook", STUB, "orders.xlsx")

    row = items(root)["orderbook"]

    assert row["status"] == "missing"
    assert requests.format_item(row).endswith(
        f"wants FY25, loaded for another period: orders.xlsx ({STUB})"
    )

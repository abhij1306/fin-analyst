"""FDD F7 on a synthetic orderbook and register: the load, the backlog sources and visibility,
and orders with no billing / billing with no order as a reconciliation."""

from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import ReconCannotRun, VisibilityUnavailable
from fin.config import load_config
from fin.db.conn import connect, utcnow
from fin.diligence.engagement import rupees
from fin.diligence.sources import ingest_source
from fin.evals.golden import COLUMNS, golden_path
from fin.evals.score import run_eval
from fin.paths import company_db_path
from fin.reconcile import RECONCILIATIONS, run_new, visibility
from tests.engagement_root import engagement_root
from tests.helpers import rows, run
from tests.orderbook_fixtures import MAPLE, write_orderbook
from tests.register_fixtures import write_registers

CENT = Decimal("0.01")


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_root(tmp_path_factory.mktemp("template"))


def load(root: Path, path: Path, kind: str) -> None:
    ingest_source(run(root), load_config(root), "acme", path, kind, None)


@pytest.fixture
def full(root: Path) -> Path:
    load(root, write_registers(root / "reg.xlsx"), "registers")
    load(root, write_orderbook(root / "ob.xlsx"), "orderbook")
    return root


def sources(root: Path) -> dict[str, dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        data = visibility.visibility(con, 1)
    return {row["source"]: row for row in data["sources"]}


def test_an_orderbook_loads_masked_with_its_lineage(full: Path) -> None:
    stored = rows(
        full,
        'SELECT customer, order_no, value, currency, billed, as_at, sheet, "row" '
        "FROM orderbook_lines ORDER BY order_no",
    )
    assert len(stored) == 4
    assert all(c.startswith("CUST-") for c, *_ in stored)
    assert MAPLE not in str(stored)
    assert stored[0][1:4] == ("O-1", Decimal("1200000.00"), "INR")
    assert str(stored[0][5]) == "2025-03-31"
    assert stored[0][6:] == ("Orderbook", 4)
    register_customer = rows(
        full, "SELECT customer FROM register_lines WHERE invoice_no = 'INV-1001'"
    )
    assert stored[0][0] == register_customer[0][0]


def test_a_row_without_a_value_is_left_out_with_a_finding(root: Path) -> None:
    load(root, write_registers(root / "reg.xlsx"), "registers")
    load(root, write_orderbook(root / "ob.xlsx", bad_value=True), "orderbook")
    [(finding, message)] = rows(
        root, "SELECT finding, message FROM findings WHERE check_name = 'not_read'"
    )
    assert finding == "row_left_out"
    assert "no value" in message
    assert rows(root, "SELECT count(*) FROM orderbook_lines")[0][0] == 3


def test_the_orderbook_backlog_is_the_unbilled_value_spread_over_its_remaining_term(
    full: Path,
) -> None:
    ob = sources(full)["orderbook"]

    days = (Decimal(365) + 183) + 0
    o2 = cents(Decimal(500000) * 365 / days)
    assert ob["items"] == 4
    assert ob["unusable_items"] == 2
    assert ob["remaining_amount"] == Decimal(900000 + 500000 + 150000)
    assert ob["covered_next_year"] == Decimal(900000) + o2
    notes = {n["note"] for n in _notes(full)}
    usd = "order in USD: not converted (no rate stated as at 2025-03-31)"
    assert {usd, "no end date: not spread"} <= notes


def test_with_no_billed_figure_in_the_file_the_unbilled_value_is_not_known(full: Path) -> None:
    with connect(company_db_path(full, "acme"), write=True) as con:
        con.execute("UPDATE orderbook_lines SET billed = NULL WHERE order_no = 'O-1'")
    assert sources(full)["orderbook"]["remaining_amount"] == Decimal(1200000 + 500000 + 150000)
    with connect(company_db_path(full, "acme"), write=True) as con:
        con.execute("UPDATE orderbook_lines SET billed = NULL")

    ob = sources(full)["orderbook"]

    assert (ob["remaining_amount"], ob["covered_next_year"]) == (None, None)
    assert ob["unusable_items"] == 4
    assert [(n["note"], n["items"]) for n in _notes(full) if n["source"] == "orderbook"] == [
        ("no billed to date in the file: unbilled value not known", 4)
    ]


def _notes(root: Path) -> list[dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        return visibility.visibility(con, 1)["notes"]


def test_billed_not_earned_is_the_register_amount_for_service_days_after_the_period_end(
    full: Path,
) -> None:
    got = sources(full)["billed_not_earned"]

    share = Decimal(360000) * 30 / 365
    assert got["items"] == 3
    assert abs(got["remaining_amount"] - share) < Decimal("0.05")
    assert got["covered_next_year"] == got["remaining_amount"]


def test_core_revenue_and_the_share_covered_are_computed_in_sql(full: Path) -> None:
    ob = sources(full)["orderbook"]

    assert ob["core_revenue"] == Decimal(360000)
    assert ob["covered_pct"] == cents(100 * ob["covered_next_year"] / Decimal(360000))


def test_a_customer_contract_counts_the_value_left_after_the_period_end(full: Path) -> None:
    with connect(company_db_path(full, "acme"), write=True) as con:
        customer = con.execute(
            "SELECT customer FROM register_lines WHERE invoice_no = 'INV-1001'"
        ).fetchone()
        assert customer is not None
        for value in (730000, None):
            con.execute(
                "INSERT INTO contracts (engagement_id, party_kind, counterparty, start_date, "
                "end_date, value, file_name, sha256, page, read_by, run_id, created_at) "
                "VALUES (1, 'customer', ?, '2024-04-01', '2026-03-31', ?, 'c.pdf', 'x', 2, "
                "'ai:claude', 'r', ?)",
                [customer[0], value, utcnow()],
            )

    got = sources(full)["contract"]

    assert got["items"] == 2
    assert got["unusable_items"] == 1
    assert got["remaining_amount"] == Decimal(365000)
    assert got["covered_next_year"] == Decimal(365000)


def test_visibility_with_nothing_loaded_is_refused(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con, pytest.raises(VisibilityUnavailable) as e:
        visibility.visibility(con, 1)
    assert e.value.code == "E961"


def test_a_source_not_loaded_is_said_so(root: Path) -> None:
    load(root, write_orderbook(root / "ob.xlsx"), "orderbook")

    text = visibility.format_visibility(visibility_data(root), rupees)

    assert "customer contracts remaining: not loaded" in text
    assert "core revenue not loaded" in text
    assert "not added together" in text


def visibility_data(root: Path) -> dict[str, Any]:
    with connect(company_db_path(root, "acme")) as con:
        return visibility.visibility(con, 1)


def test_an_order_whose_term_is_over_adds_nothing_still_to_come(full: Path) -> None:
    with connect(company_db_path(full, "acme"), write=True) as con:
        con.execute(
            "UPDATE orderbook_lines SET end_date = DATE '2025-03-31' WHERE order_no = 'O-1'"
        )

    ob = sources(full)["orderbook"]

    assert ob["remaining_amount"] == Decimal(500000 + 150000)
    assert "term over" in {n["note"] for n in _notes(full)}


def test_the_orderbook_date_is_shown_and_flagged_when_not_the_period_end(full: Path) -> None:
    text = visibility.format_visibility(visibility_data(full), rupees)
    assert "orderbook as at 2025-03-31 (ob.xlsx)" in text
    assert "not the period end" not in text

    with connect(company_db_path(full, "acme"), write=True) as con:
        con.execute("UPDATE orderbook_lines SET as_at = DATE '2025-04-30'")
    data = visibility_data(full)

    assert data["orderbook"]["as_at"].isoformat() == "2025-04-30"
    assert "orderbook as at 2025-04-30 (ob.xlsx): not the period end 2025-03-31" in (
        visibility.format_visibility(data, rupees)
    )


def test_orders_with_no_billing_and_billing_with_no_order(root: Path) -> None:
    load(root, write_registers(root / "reg.xlsx"), "registers")
    load(root, write_orderbook(root / "ob.xlsx", omit_second=True), "orderbook")

    (result,) = run_new(run(root), "acme", "orderbook_vs_register", "FY25")

    by_key = {line["key"].split(" (")[0]: line for line in result["lines"]}
    order = by_key["O-2"]
    assert (order["kind"], order["left_amount"], order["needs_query"]) == (
        "left_only", Decimal("500000.00"), True
    )  # fmt: skip
    assert "billed to date per the orderbook" in order["note"]
    billing = [x for x in result["lines"] if x["key"].startswith("billing ")]
    assert len(billing) == 1
    assert billing[0]["kind"] == "right_only"
    assert billing[0]["right_amount"] == Decimal("80000.00")
    assert not billing[0]["needs_query"]
    assert "O-1" not in by_key


def test_a_foreign_currency_order_has_no_rupee_amount_and_is_never_queried(full: Path) -> None:
    with connect(company_db_path(full, "acme"), write=True) as con:
        con.execute(
            "DELETE FROM register_lines WHERE customer = (SELECT customer FROM register_lines "
            "WHERE invoice_no = 'INV-1002')"
        )

    (result,) = run_new(run(full), "acme", "orderbook_vs_register", "FY25")

    usd = next(x for x in result["lines"] if x["key"].startswith("O-3"))
    assert usd["left_amount"] is None
    assert not usd["needs_query"]
    assert "USD" in usd["note"]


def test_the_reconciliation_needs_both_inputs(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con, pytest.raises(ReconCannotRun):
        RECONCILIATIONS["orderbook_vs_register"][0](
            con, "acme", {"engagement_id": 1, "periods": "FY25"}, "FY25"
        )


def test_golden_lines_for_visibility_score_pass_and_a_planted_wrong_one_fails(full: Path) -> None:
    ob = sources(full)["orderbook"]
    golden = golden_path(full, "acme")
    golden.parent.mkdir(parents=True, exist_ok=True)

    def line(kind: str, expected: Decimal) -> str:
        values = {c: "" for c in COLUMNS} | {
            "kind": kind, "period": "FY25", "ledger": "orderbook", "expected": str(expected),
            "unit": "rupees", "source": "ob.xlsx Orderbook", "checked": "yes",
        }  # fmt: skip
        return ",".join(values[c] for c in COLUMNS)

    golden.write_text(
        "\n".join(
            [
                ",".join(COLUMNS),
                line("backlog_remaining", ob["remaining_amount"]),
                line("visibility_covered", ob["covered_next_year"] + 1000),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = run_eval(run(full), "acme")

    assert [c["outcome"] for c in result["checks"]] == ["pass", "fail"]

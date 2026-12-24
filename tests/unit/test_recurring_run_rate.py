"""The run-rate, the retention headline and the first register year on small registers written
straight into a company database, each figure worked by hand. A line is (customer, product, invoice
date, amount, quantity, service dates, contract dates); a product is own_service and recurring
unless its name says otherwise (Bolts: hardware, not recurring; Resold licence: resale, recurring).
"""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.claims import store
from fin.db.conn import connect, utcnow
from fin.db.schema import ensure_database
from fin.diligence import analyses, gates, requests
from fin.diligence.adjustments import list_adjustments
from fin.paths import company_db_path
from fin.reconcile.recast_run import format_result, run_recast
from tests.engagement_root import new_folder
from tests.helpers import query, run

D = Decimal
Dates = tuple[date, date] | None
Line = tuple[str, str, date, int, int, Dates, Dates]
PLAN = "Plan"
CLASSES = {"Bolts": ("hardware", False), "Resold licence": ("resale", True)}


def year_of(start: date) -> tuple[date, date]:
    return start, date(start.year + 1, start.month, start.day) - timedelta(days=1)


def month_of(year: int, month: int) -> tuple[date, date]:
    after = date(year + month // 12, month % 12 + 1, 1)
    return date(year, month, 1), after - timedelta(days=1)


def months(first: int, last: int) -> list[tuple[int, int]]:
    """(year, month) from April of `first` to March of `last`."""
    return [(y, m) for y in range(first, last + 1) for m in range(1, 13)
            if (first, 4) <= (y, m) <= (last, 3)]  # fmt: skip


def company(root: Path, lines: list[Line], periods: str = "FY24,FY25,FY26") -> Path:
    """acme with the open engagement, one register file of `lines` and its products confirmed."""
    new_folder(root)
    path = company_db_path(root, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES (?, 'open', 'r0', ?)",
            [periods, utcnow()],
        )
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'registers', 'reg.xlsx', 'x', 'x', 'FY26', "
            "'2023-04-01', '2026-03-31', 'audited', 'registers', 'loaded', 'r0', ?)",
            [utcnow()],
        )
        for row, (customer, product, billed, amount, quantity, service, contract) in enumerate(
            lines, start=2
        ):
            fiscal = f"FY{(billed.year + (billed.month > 3)) % 100}"
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
                "invoice_date, product, quantity, rate, amount_inr, period, service_start, "
                "service_end, contract_start, contract_end, run_id) VALUES (1, 'Sales', ?, "
                "'sales', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'r0')",
                [row, customer, f"INV-{row}", billed, product, quantity,
                 None if quantity == 0 else D(amount) / quantity, amount, fiscal,
                 *(service or (None, None)), *(contract or (None, None))],
            )  # fmt: skip
        for product in {line[1] for line in lines}:
            chosen, recurring = CLASSES.get(product, ("own_service", True))
            con.execute(
                "INSERT INTO product_classes (product, status, class, recurring, confidence, "
                "reason, run_id, changed_at) VALUES (?, 'confirmed', ?, ?, 0.9, 'r', 'r0', ?)",
                [product, chosen, recurring, utcnow()],
            )
    return root


def table(root: Path, name: str) -> list[dict[str, Any]]:
    """One table of `fin analytics`; no rows when it does not apply to the company."""
    with connect(company_db_path(root, "acme")) as con:
        found = analyses.read(con, root, "acme", "analytics")
    return next((t["rows"] for t in found if t["name"] == name), [])


def headline(root: Path) -> dict[str, tuple[Decimal, Decimal]]:
    return {
        r["period"]: (r["net_retention"], r["gross_retention"])
        for r in query(root, "SELECT * FROM retention_by_basis WHERE basis = 'run_rate'")
    }


@pytest.fixture
def steady(tmp_path: Path) -> Path:
    """Ten customers on flat annual contracts of 120000 billed on the first day, five from 1 July
    and five from 1 October."""
    starts = [(y, m, n) for y in (2023, 2024, 2025) for m in (7, 10) for n in range(5)]
    lines: list[Line] = [
        (f"C{m}-{n}", PLAN, date(y, m, 1), 120000, 1, year_of(date(y, m, 1)), None)
        for y, m, n in starts
    ]
    return company(tmp_path / "data", lines)


def test_a_half_of_the_first_register_year_is_no_base_for_growth(steady: Path) -> None:
    rows = {r["label"]: r for r in table(steady, "halves") if r["class"] == "all"}

    first = rows["FY25-H1"]
    assert (first["prior_revenue"], first["growth"]) == (D("150819.65"), None)
    assert first["note"].startswith("not comparable: no sales register before 2023-04-01")
    assert first["note"].endswith("is missing from FY24-H1")
    assert rows["FY25-H2"]["growth"] == D("-0.002740")
    assert rows["FY26-H1"]["growth"] == D("0.002050")
    assert rows["FY26-H1"]["note"] is None


def test_a_stray_line_of_the_year_before_is_not_its_register(steady: Path) -> None:
    before = [note for note in (r["note"] for r in table(steady, "halves")) if note]
    with connect(company_db_path(steady, "acme"), write=True) as con:
        con.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, invoice_no, '
            "invoice_date, product, amount_inr, run_id) VALUES (1, 'Sales', 99, 'sales', 'C7-0', "
            "'INV-99', '2023-03-28', ?, 5000, 'r0')",
            [PLAN],
        )

    assert [note for note in (r["note"] for r in table(steady, "halves")) if note] == before
    [fy24, _fy25, _fy26] = run_recast(run(steady), "acme", None)
    assert "not comparable: no sales register before 2023-04-01" in fy24["notes"][0]
    asked = {r["item"]: r["status"] for r in requests.request_list(run(steady), "acme")["items"]}
    assert (asked["registers"], asked["registers_year_before"]) == ("loaded", "missing")


def test_the_run_rate_retention_of_a_steady_business_is_one(steady: Path) -> None:
    rows = {r["period"]: r for r in table(steady, "run_rate")}

    assert {p: r["run_rate"] for p, r in rows.items()} == {
        "FY24": D(1200000), "FY25": D(1200000), "FY26": D(1200000),
    }  # fmt: skip
    assert headline(steady) == {"FY25": (D(1), D(1)), "FY26": (D(1), D(1))}
    assert rows["FY26"]["settled"] is False


def test_a_period_end_with_later_invoices_not_loaded_is_shown_as_provisional(steady: Path) -> None:
    said = "provisional: invoices up to 2026-09-30 not loaded"

    for name in ("run_rate", "retention_bases", "retention_bridge"):
        notes = {
            r["period"]: r["note"]
            for r in table(steady, name)
            if r.get("basis", "run_rate") == "run_rate" and r["period"] != "FY24"
        }
        assert notes == {"FY25": None, "FY26": said}, name
    by_year = [r for r in table(steady, "retention_bases") if r["basis"] == "customer"]
    assert {r["note"] for r in by_year} == {None}
    books = (
        "SELECT source FROM books_measures() WHERE measure = 'net_retention' AND period = 'FY26'"
    )
    [row] = query(steady, books)
    assert row["source"].endswith(f"; {said}")


def test_a_contract_billed_yearly_annualises_each_years_line(tmp_path: Path) -> None:
    contract = (date(2023, 4, 1), date(2026, 3, 31))
    lines: list[Line] = [
        ("A", PLAN, date(y, 4, 1), 1200000, 1, year_of(date(y, 4, 1)), contract)
        for y in (2023, 2024, 2025)
    ]
    root = company(tmp_path / "data", [*lines, ("A", "Bolts", date(2025, 12, 1), 5, 1, None, None)])

    rows = table(root, "run_rate")

    assert [r["run_rate"] for r in rows] == [D(1200000)] * 3
    assert headline(root)["FY25"] == (D(1), D(1))


def test_instalments_with_only_contract_dates_are_left_out_and_said(tmp_path: Path) -> None:
    contract = (date(2023, 4, 1), date(2026, 3, 31))
    lines: list[Line] = [
        ("A", PLAN, date(y, 4, 1), 1000000, 1, None, contract) for y in (2023, 2024, 2025)
    ]
    lines.append(("B", PLAN, date(2023, 6, 1), 1000000, 1, None, year_of(date(2023, 6, 1))))
    root = company(tmp_path / "data", lines)

    first = table(root, "run_rate")[0]

    assert (first["run_rate"], first["lines_left_out"]) == (D(1000000), 3)
    assert first["left_out_share"] == D("0.750000")
    assert first["note"].endswith("contract billed in parts with no service dates")


def test_monthly_time_and_material_billed_in_arrears_keeps_its_retention(tmp_path: Path) -> None:
    lines: list[Line] = []
    for year, month in months(2023, 2026):
        service = month_of(year, month)
        billed = service[1] + timedelta(days=5)
        if billed <= date(2026, 3, 31):
            lines.append(("A", PLAN, billed, 100000, 1, service, None))
            lines.append(("B", PLAN, billed, 300000, 1, service, None))
    root = company(tmp_path / "data", lines)

    rows = {r["period"]: r for r in table(root, "run_rate")}

    assert (rows["FY24"]["run_rate"], rows["FY25"]["run_rate"]) == (D(4800000), D(4800000))
    assert headline(root) == {"FY25": (D(1), D(1)), "FY26": (D(1), D(1))}
    assert rows["FY26"]["note"].startswith("provisional: invoices up to ")
    [bridge] = [r for r in table(root, "retention_bridge")
                if (r["period"], r["basis"]) == ("FY26", "run_rate")]  # fmt: skip
    assert (bridge["lost_revenue"], bridge["note"]) == (D(0), rows["FY26"]["note"])


def test_a_goods_company_gets_no_run_rate_no_recast_and_plain_growth(tmp_path: Path) -> None:
    lines: list[Line] = [
        ("A", "Bolts", date(y, m, 10), 100000 if (y, m) < (2024, 4) else 110000, 10, None, None)
        for y, m in months(2023, 2026)
    ]
    root = company(tmp_path / "data", lines)

    results = run_recast(run(root), "acme", None)

    assert table(root, "run_rate") == []
    assert headline(root) == {}
    halves = {r["label"]: r for r in table(root, "halves") if r["class"] == "all"}
    assert halves["FY25-H1"]["growth"] == D("0.100000")
    assert {r["note"] for r in halves.values()} == {None}
    assert [len(r["lines"]) for r in results] == [1, 1, 1]
    assert results[0]["lines"][0]["note"].startswith("no sales line has service dates")
    assert list_adjustments(run(root), "acme") == []
    with connect(company_db_path(root, "acme")) as con:
        checks = gates.evaluate(gates.context(con, root, "acme"))
    [g3] = [g for g in checks if g["gate"] == "G3"]
    assert [x["ok"] for x in g3["checklist"]] == [True, True, True]


def test_a_recurring_credit_note_changes_the_price_not_the_volume(tmp_path: Path) -> None:
    root = company(
        tmp_path / "data",
        [
            ("A", PLAN, date(2024, 4, 1), 1200000, 10, year_of(date(2024, 4, 1)), None),
            ("A", PLAN, date(2025, 4, 1), 1200000, 10, year_of(date(2025, 4, 1)), None),
            ("A", PLAN, date(2025, 4, 2), -120000, 10, year_of(date(2025, 4, 1)), None),
        ],
        periods="FY25,FY26",
    )
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET order_type = 'Credit note' WHERE amount_inr < 0")

    [bridge] = [
        r for r in query(root, "SELECT * FROM retention_bridge()") if r["basis"] == "run_rate"
    ]

    assert (bridge["contraction_volume"], bridge["contraction_price"]) == (D(0), D(120000))


def test_net_credits_tie_the_bridge_to_core_revenue(tmp_path: Path) -> None:
    root = company(
        tmp_path / "data",
        [
            ("A", "Bolts", date(2023, 5, 1), 500000, 5, None, None),
            ("B", "Bolts", date(2023, 5, 1), 900000, 9, None, None),
            ("A", "Bolts", date(2024, 5, 1), 600000, 6, None, None),
            ("B", "Bolts", date(2024, 5, 1), -200000, -2, None, None),
        ],
        periods="FY24,FY25",
    )

    [bridge] = query(root, "SELECT * FROM retention_bridge()")

    assert (bridge["current_revenue"], bridge["net_credits"], bridge["core_revenue"]) == (
        D(600000), D(-200000), D(400000),
    )  # fmt: skip
    [total] = query(root, "SELECT * FROM product_pvm_summary")
    assert (total["volume_effect"], total["not_priced_change"], total["change"]) == (
        D(-800000), D(-200000), D(-1000000),
    )  # fmt: skip
    ties = query(root, "SELECT parts, total FROM databook_checks WHERE check_no = 6")
    assert ties
    assert all(r["parts"] == r["total"] for r in ties)


def test_a_shorter_term_at_the_same_yearly_price_is_volume_not_price(tmp_path: Path) -> None:
    quarter = (date(2024, 4, 5), date(2024, 7, 4))
    root = company(
        tmp_path / "data",
        [
            ("A", PLAN, date(2023, 4, 5), 100000, 100, year_of(date(2023, 4, 5)), None),
            ("A", PLAN, date(2024, 4, 5), 25000, 100, quarter, None),
        ],
        periods="FY24,FY25",
    )

    [row] = query(root, "SELECT * FROM product_pvm")

    assert (row["per"], row["prior_quantity"], row["quantity"]) == ("unit-year", D(100), D(25))
    assert (row["prior_price"], row["price"]) == (D(1000), D(1000))
    assert (row["price_effect"], row["volume_effect"]) == (D(0), D(-75000))


def test_a_resold_subscription_is_resale_and_recurring(tmp_path: Path) -> None:
    term = year_of(date(2023, 4, 1))
    root = company(
        tmp_path / "data",
        [
            ("A", "Resold licence", date(2023, 4, 1), 700000, 1, term, None),
            ("A", PLAN, date(2023, 4, 1), 200000, 1, term, None),
            ("A", "Bolts", date(2023, 4, 1), 100000, 1, None, None),
        ],
        periods="FY24",
    )

    rows = query(root, "SELECT class, recurring, share FROM revenue_by_class ORDER BY share DESC")

    assert [(r["class"], r["recurring"], r["share"]) for r in rows] == [
        ("resale", True, D("0.700000")),
        ("own_service", True, D("0.200000")),
        ("hardware", False, D("0.100000")),
    ]
    assert table(root, "run_rate")[0]["run_rate"] == D(900000)


def add_purchase(root: Path, amount: int) -> None:
    """The purchase of INV-2, matched by Purchase Id."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET purchase_id = 'P1' WHERE invoice_no = 'INV-2'")
        con.execute(
            'INSERT INTO register_lines (file_id, sheet, "row", kind, vendor, invoice_no, '
            "invoice_date, amount_inr, period, purchase_id, run_id) VALUES (1, 'Purchase', 2, "
            "'purchase', 'VEN-0001', 'PO-1', '2024-01-01', ?, 'FY24', 'P1', 'r0')",
            [amount],
        )


@pytest.fixture
def resold(tmp_path: Path) -> Path:
    """A licence of 1000000 for calendar 2024 billed on 1 January, bought for 900000: 275
    of its 366 days fall in FY25, so 751366.12 of the revenue and 676229.51 of the cost move."""
    term = (date(2024, 1, 1), date(2024, 12, 31))
    root = company(
        tmp_path / "data",
        [("A", "Resold licence", date(2024, 1, 1), 1000000, 1, term, None)],
        periods="FY24,FY25",
    )
    add_purchase(root, 900000)
    return root


def test_the_recast_moves_the_matched_purchase_cost_with_the_revenue(resold: Path) -> None:
    fy24, _fy25 = run_recast(run(resold), "acme", None)

    cost = next(x for x in fy24["lines"] if x["level"] == "cost")
    assert (cost["left_amount"], cost["right_amount"]) == (D("223770.49"), D(900000))
    assert "every sales line moved has a matched purchase" in cost["note"]
    effects = [
        (a["period"], a["revenue_effect"], a["cost_effect"], a["amount"])
        for a in list_adjustments(run(resold), "acme")
    ]
    assert effects == [
        ("FY24", D("-751366.12"), D("-676229.51"), D("-75136.61")),
        ("FY25", D("751366.12"), D("676229.51"), D("75136.61")),
    ]


def test_a_cost_moves_from_the_year_its_purchase_was_invoiced_in(resold: Path) -> None:
    with connect(company_db_path(resold, "acme"), write=True) as con:
        con.execute(
            "UPDATE register_lines SET invoice_date = '2024-04-10', period = 'FY25' "
            "WHERE kind = 'purchase'"
        )

    run_recast(run(resold), "acme", None)

    assert [(a["period"], a["cost_effect"]) for a in list_adjustments(run(resold), "acme")] == [
        ("FY24", D("223770.49")),
        ("FY25", D("-223770.49")),
    ]


def test_a_contract_billed_once_upfront_keeps_its_retention(tmp_path: Path) -> None:
    """36 months billed on the first day: no invoice in FY25 or FY26, the same run-rate."""
    term = (date(2023, 4, 1), date(2026, 3, 31))
    root = company(tmp_path / "data", [("A", PLAN, date(2023, 4, 1), 360000, 1, term, None)])

    assert headline(root) == {"FY25": (D(1), D(1)), "FY26": (D(1), D(1))}
    [bridge] = [r for r in table(root, "retention_bridge")
                if (r["period"], r["basis"]) == ("FY26", "run_rate")]  # fmt: skip
    assert bridge["lost_revenue"] == 0


def test_the_share_moved_without_a_purchase_and_the_first_year_are_said(resold: Path) -> None:
    with connect(company_db_path(resold, "acme"), write=True) as con:
        con.execute("DELETE FROM register_lines WHERE kind = 'purchase'")

    results = run_recast(run(resold), "acme", None)

    first, second = list_adjustments(run(resold), "acme")
    assert "100.0% of the revenue moved has no matched purchase" in first["description"]
    assert first["amount"] == D("-751366.12")
    assert "not comparable: no sales register before 2023-04-01" in first["description"]
    assert "the reduction overstated" in first["description"]
    assert "not comparable" not in second["description"]
    assert "not comparable" in format_result(results[0], str, full=True)


def test_a_register_that_is_not_the_reported_revenue_is_said_on_the_adjustment(
    resold: Path,
) -> None:
    with connect(company_db_path(resold, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO stated_figures (account, fiscal_year, period, period_months, period_end, "
            "scope, value, reason, actor, status, run_id, stated_at) VALUES ('revenue', 'FY24', "
            "'FY24', 12, '2024-03-31', 'standalone', 1250000, 'r', 'user', 'stated', 'r0', ?)",
            [utcnow()],
        )

    run_recast(run(resold), "acme", None)

    first, second = list_adjustments(run(resold), "acme")
    assert "₹1,250,000.00" in first["description"]
    assert "reported revenue" in first["description"]
    assert "reported revenue" not in second["description"]


def claim(root: Path, measure: str, value: str) -> dict[str, Any]:
    return store.add(
        run(root),
        "acme",
        measure=measure,
        period="FY25",
        value=value,
        source=(None, None, "the CFO"),
        actor="user",
    )


def test_net_retention_above_one_is_a_claim_on_the_run_rate(steady: Path) -> None:
    row = claim(steady, "net_retention", "1.02")

    assert (row["verdict"], row["books_value"]) == ("books_lower", D(1))
    assert row["books_source"] == "retention_by_basis (annualised recurring run-rate, core)"


def test_shares_tie_at_the_precision_stated_and_the_total_base_counts_pass_through(
    tmp_path: Path,
) -> None:
    root = company(
        tmp_path / "data",
        [
            ("A", "Bolts", date(2023, 5, 1), 10000, 1, None, None),
            ("A", "Bolts", date(2024, 5, 1), 5477, 1, None, None),
            ("B", "Bolts", date(2024, 5, 1), 4523, 1, None, None),
            ("P", "Bolts", date(2024, 5, 1), 30000, 1, None, None),
        ],
        periods="FY24,FY25",
    )
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO passthrough_customers VALUES (1, 'P', 'email', 'r0', ?)", [utcnow()]
        )

    assert claim(root, "gross_retention", "0.55")["verdict"] == "ties"
    assert claim(root, "gross_retention", "0.548")["verdict"] == "ties"
    assert claim(root, "gross_retention", "0.54")["verdict"] == "books_higher"
    assert claim(root, "top1_share", "0.55")["books_value"] == D("0.5477")
    assert claim(root, "top1_share_total", "0.75")["verdict"] == "ties"

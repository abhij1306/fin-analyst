"""SPEC-22 row 5 (items 7 and 9): duplicate customers, customer groups, concentration depth, the
top customer trail and the customer profile, on register lines written straight into a company
database. Answer key worked by hand (core, annual periods FY23 to FY25):

- C1 Bluefin Retail Pvt Ltd (id 1120): FY23 500000, FY24 600000, FY25 400000, Mumbai.
- C2 BLUEFIN RETAIL PRIVATE LIMITED (id 1120): FY25 300000, Mumbai. The same customer as C1.
- C3 Heron Foods Pvt Ltd (id 1130): FY24 200000; FY25 250000 and a support line 50000, no location.
- C4 Heron Beverages Pvt Ltd (id 1131): FY23 100000, none in FY24, FY25 150000, Pune.
- C5 Kite Logistics LLP (id 1140): FY23 50000, FY24 80000, none in FY25, Pune.

FY25 core: 1150000 from four customers; top 1 is C1, 400000 (0.347826). With C2 merged into C1,
three customers and top 1 700000 (0.608696). With C3 and C4 in one group, top 1 is the group,
450000 (0.391304).
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

from fin.actor import USER
from fin.audit.errors import CustomerGroupingInvalid
from fin.cli import app
from fin.config import write_default_config
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import customer_groups, customer_merges, customers
from fin.diligence.customer_merges import name_key
from fin.paths import audit_db_path, company_db_path
from fin.playbook.entries import NewEntry
from fin.services import playbook as playbook_services
from tests.helpers import query, run

D = Decimal
NAMES = {
    "CUST-0001": ("Bluefin Retail Pvt Ltd", "1120"),
    "CUST-0002": ("BLUEFIN RETAIL PRIVATE LIMITED", "1120"),
    "CUST-0003": ("Heron Foods Pvt Ltd", "1130"),
    "CUST-0004": ("Heron Beverages Pvt Ltd", "1131"),
    "CUST-0005": ("Kite Logistics LLP", "1140"),
}
GROUP_NAME = "Heron Holdings Ltd"
SUB, SUPPORT = "Subscription", "Support"
LINES = [
    ("CUST-0001", SUB, "FY23", 500000, "Mumbai"),
    ("CUST-0001", SUB, "FY24", 600000, "Mumbai"),
    ("CUST-0001", SUB, "FY25", 400000, "Mumbai"),
    ("CUST-0002", SUB, "FY25", 300000, "Mumbai"),
    ("CUST-0003", SUB, "FY24", 200000, None),
    ("CUST-0003", SUB, "FY25", 250000, " "),
    ("CUST-0003", SUPPORT, "FY25", 50000, None),
    ("CUST-0004", SUB, "FY23", 100000, "Pune"),
    ("CUST-0004", SUB, "FY25", 150000, "Pune"),
    ("CUST-0005", SUB, "FY23", 50000, "Pune"),
    ("CUST-0005", SUB, "FY24", 80000, "Pune"),
]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("groups") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    path = company_db_path(data, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (periods, status, opened_run_id, opened_at) "
            "VALUES ('FY23,FY24,FY25', 'open', 'r0', ?)",
            [utcnow()],
        )
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (1, 1, 'registers', 'reg.xlsx', 'x', 'x', 'FY25', "
            "'2024-04-01', '2025-03-31', 'audited', 'registers', 'loaded', 'r0', ?)",
            [utcnow()],
        )
        for token, (real, _) in NAMES.items():
            con.execute(
                "INSERT INTO mask_values (token, kind, real_value, match_key, first_file_id, "
                "run_id) VALUES (?, 'customer', ?, ?, 1, 'r0')",
                [token, real, " ".join(real.split()).casefold()],
            )
        for row, (customer, product, period, amount, place) in enumerate(LINES):
            con.execute(
                'INSERT INTO register_lines (file_id, sheet, "row", kind, customer, customer_id, '
                "invoice_no, invoice_date, product, amount_inr, period, location, run_id) VALUES "
                "(1, 'Sales', ?, 'sales', ?, ?, ?, '2024-05-10', ?, ?, ?, ?, 'r0')",
                [row, customer, NAMES[customer][1], f"INV-{row}", product, amount, period, place],
            )
        for year in ("FY23", "FY24", "FY25"):
            con.execute(
                "INSERT INTO documents (file_name, sha256, version, fiscal_year, scope, status, "
                "archive_path, run_id, ingested_at, basis) VALUES (?, ?, 1, ?, 'standalone', "
                "'loaded', 'x', 'r0', now(), 'audited')",
                [f"fs{year}.pdf", year, year],
            )
        customers.sync(con, "r0")
    return data


def fy25_core(root: Path, source: str) -> dict[str, Any]:
    rows = query(root, f"SELECT * FROM {source} WHERE period = 'FY25' AND segment = 'core'")
    assert len(rows) == 1
    return rows[0]


def cli(root: Path, args: list[str]) -> str:
    result = CliRunner().invoke(app, args, env={"FIN_DATA_DIR": str(root)})
    assert result.exit_code == 0, result.output
    return result.output


def groups_file(root: Path, proposals: list[dict[str, Any]]) -> Path:
    path = root / "groups.json"
    path.write_text(json.dumps(proposals), encoding="utf-8")
    return path


def heron(reason: str = "parent named in the supply contract") -> list[dict[str, Any]]:
    return [
        {
            "customer": customer,
            "group": GROUP_NAME,
            "confidence": 0.9,
            "reason": reason,
            "source": "contracts/msa.pdf page 2",
        }
        for customer in ("CUST-0003", "CUST-0004")
    ]


def test_name_key_ignores_case_punctuation_and_legal_forms() -> None:
    assert name_key("Bluefin Retail Pvt. Ltd.") == "bluefin retail"
    assert name_key("BLUEFIN RETAIL PRIVATE LIMITED") == "bluefin retail"
    assert name_key("Heron Foods Pvt Ltd") != name_key("Heron Beverages Pvt Ltd")


def test_duplicates_are_proposed_by_token_and_never_merge_until_confirmed(root: Path) -> None:
    added = customer_merges.find_duplicates(run(root), "acme")
    assert added == [
        {
            "customer": "CUST-0002",
            "into_customer": "CUST-0001",
            "reason": "same name after normalising; same customer id",
        }
    ]
    assert customer_merges.find_duplicates(run(root), "acme") == []

    unmerged = fy25_core(root, "customer_concentration")
    assert (unmerged["customers"], unmerged["top1_share"]) == (4, D("0.347826"))
    merged = fy25_core(root, "concentration_of(true, false)")
    assert (merged["customers"], merged["top1_revenue"]) == (3, D("700000.00"))
    assert merged["top1_share"] == D("0.608696")

    merge_id = customer_merges.list_merges(run(root), "acme", True)[0]["merge_id"]
    customer_merges.decide(run(root), "acme", [merge_id], "confirmed", actor=USER)
    after = fy25_core(root, "customer_concentration")
    assert (after["customers"], after["top1_share"]) == (3, D("0.608696"))
    retention = query(
        root, "SELECT * FROM retention_by_basis WHERE basis = 'customer' AND period = 'FY25'"
    )[0]
    assert (retention["prior_units"], retention["new_units"]) == (3, 1)


def test_customers_with_one_gstin_are_proposed_from_the_registers_and_a_customer_master(
    root: Path,
) -> None:
    one, two = "27ZZZZZ1003Z1Z5", "29ZZZZZ1004Z1Z5"
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE register_lines SET gstin = ? WHERE customer = 'CUST-0003'", [one])
        con.execute("UPDATE register_lines SET gstin = ? WHERE customer = 'CUST-0004'", [two])
        con.execute("CREATE SCHEMA IF NOT EXISTS plain")
        con.execute(
            "CREATE TABLE plain.cust_master (customer_name VARCHAR, gstin VARCHAR, "
            "supplier_gstin VARCHAR)"
        )
        con.execute(
            "INSERT INTO plain.cust_master SELECT *, '27ZZZZZ1009Z1Z5' FROM (VALUES "
            "((SELECT real_value FROM mask_values WHERE token = 'CUST-0005'), ?), "
            "('CUST-0001', 'URP'), ('CUST-0003', 'URP'), ('CUST-0999', ?))",
            [one.lower(), two],
        )
        con.execute(
            "INSERT INTO table_sheets VALUES ('cust_master', 999, 'Master', 1, 2, 4, NULL, NULL)"
        )

    added = customer_merges.find_duplicates(run(root), "acme")

    assert [(x["customer"], x["into_customer"], x["reason"]) for x in added] == [
        ("CUST-0002", "CUST-0001", "same name after normalising; same customer id"),
        ("CUST-0005", "CUST-0003", "same GSTIN"),
    ]


@pytest.mark.parametrize("typed", ["NA", "n/a", "0", "-", "000", "nil"])
def test_a_placeholder_id_is_not_an_id(typed: str) -> None:
    assert not customer_merges._is_id(typed)
    assert customer_merges._is_id("C-001")


def test_the_key_names_each_token_in_a_file_and_prints_only_its_path(root: Path) -> None:
    customer_merges.find_duplicates(run(root), "acme")

    result = CliRunner().invoke(app, ["customers", "key", "acme"], env={"FIN_DATA_DIR": str(root)})

    path = root / "exports" / "acme" / "customer_key.xlsx"
    assert result.stdout == f"{path}\n"
    rows = list(load_workbook(path).worksheets[0].iter_rows(values_only=True))
    names = {r[0]: r[1] for r in rows[1:]}
    assert all(names.values())
    merge = next(r for r in rows if r[0] == "CUST-0002")
    assert (merge[4], merge[5]) == ("CUST-0001", names["CUST-0001"])
    assert names["CUST-0001"] not in result.output


def test_a_rejected_merge_is_not_proposed_again(root: Path) -> None:
    customer_merges.find_duplicates(run(root), "acme")
    merge_id = customer_merges.list_merges(run(root), "acme")[0]["merge_id"]
    customer_merges.decide(run(root), "acme", [merge_id], "rejected", actor=USER)

    assert customer_merges.find_duplicates(run(root), "acme") == []
    assert fy25_core(root, "customer_concentration")["customers"] == 4
    again = run(root)
    with pytest.raises(CustomerGroupingInvalid, match=r"E880.*#1 is rejected"):
        customer_merges.decide(again, "acme", [merge_id], "rejected", actor=USER)


def test_an_unknown_merge_id_is_refused(root: Path) -> None:
    r = run(root)
    with pytest.raises(CustomerGroupingInvalid, match="no customer merge with id 9"):
        customer_merges.decide(r, "acme", [9], "confirmed", actor=USER)


def test_a_merge_into_a_customer_merged_since_follows_it(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
            "changed_at) VALUES ('CUST-0005', 'CUST-0004', 'r', 'proposed', 'r', ?), "
            "('CUST-0004', 'CUST-0003', 'r', 'proposed', 'r', ?)",
            [utcnow(), utcnow()],
        )
    customer_merges.decide(run(root), "acme", [2], "confirmed", actor=USER)
    customer_merges.decide(run(root), "acme", [1], "confirmed", actor=USER)
    assert query(root, "SELECT * FROM customer_merge_map ORDER BY customer") == [
        {"customer": "CUST-0004", "into_customer": "CUST-0003"},
        {"customer": "CUST-0005", "into_customer": "CUST-0003"},
    ]


def test_rejecting_a_confirmed_merge_undoes_only_that_merge(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
            "changed_at) VALUES ('CUST-0005', 'CUST-0004', 'r', 'proposed', 'r', ?), "
            "('CUST-0004', 'CUST-0003', 'r', 'proposed', 'r', ?)",
            [utcnow(), utcnow()],
        )
    customer_merges.decide(run(root), "acme", [1, 2], "confirmed", actor=USER)
    customer_merges.decide(run(root), "acme", [2], "rejected", actor=USER)

    assert query(root, "SELECT * FROM customer_merge_map") == [
        {"customer": "CUST-0005", "into_customer": "CUST-0004"}
    ]
    stored = query(root, "SELECT customer, into_customer, status FROM customer_merges ORDER BY 1")
    assert stored == [
        {"customer": "CUST-0004", "into_customer": "CUST-0003", "status": "rejected"},
        {"customer": "CUST-0005", "into_customer": "CUST-0004", "status": "confirmed"},
    ]
    r = run(root)
    customer_merges.decide(r, "acme", [2], "confirmed", actor=USER)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO customer_merges (customer, into_customer, reason, status, run_id, "
            "changed_at) VALUES ('CUST-0003', 'CUST-0005', 'r', 'proposed', 'r', ?)",
            [utcnow()],
        )
    r = run(root)
    with pytest.raises(CustomerGroupingInvalid, match="CUST-0003 would be merged into itself"):
        customer_merges.decide(r, "acme", [3], "confirmed", actor=USER)


def test_a_merge_keeps_the_register_total_and_the_filed_name(root: Path) -> None:
    def totals() -> tuple[Any, Any]:
        rows = query(
            root,
            "SELECT (SELECT sum(revenue) FROM customer_concentration) AS views, "
            "(SELECT sum(amount_inr) FROM register_lines WHERE kind = 'sales') AS register",
        )
        return rows[0]["views"], rows[0]["register"]

    before = totals()
    customer_merges.find_duplicates(run(root), "acme")
    assert fy25_core(root, "concentration_of(true, false)")["class"] == "inference"
    customer_merges.decide(run(root), "acme", [1], "confirmed", actor=USER)

    assert totals() == before
    assert before[0] == before[1]
    assert fy25_core(root, "customer_concentration")["class"] == "confirmed"
    traced = query(
        root,
        "SELECT DISTINCT customer, filed_customer FROM sales_lines WHERE filed_customer = "
        "'CUST-0002'",
    )
    assert traced == [{"customer": "CUST-0001", "filed_customer": "CUST-0002"}]


def test_a_pass_through_list_keeps_the_unmerged_customers_in_core(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO passthrough_customers VALUES (1, 'CUST-0002', 'email', 'r', ?)", [utcnow()]
        )
    assert fy25_core(root, "customer_concentration")["customers"] == 3
    customer_merges.find_duplicates(run(root), "acme")
    customer_merges.decide(run(root), "acme", [1], "confirmed", actor=USER)
    rows = query(
        root,
        "SELECT filed_customer, segment FROM sales_lines WHERE period = 'FY25' "
        "AND customer = 'CUST-0001' ORDER BY filed_customer",
    )
    assert rows == [
        {"filed_customer": "CUST-0001", "segment": "core"},
        {"filed_customer": "CUST-0002", "segment": "passthrough"},
    ]
    assert fy25_core(root, "customer_concentration")["customers"] == 3


def test_a_group_of_a_customer_merged_since_is_not_confirmed(root: Path) -> None:
    customer_groups.propose(run(root), "acme", [heron()[0] | {"customer": "CUST-0002"}])
    customer_merges.find_duplicates(run(root), "acme")
    customer_merges.decide(run(root), "acme", [1], "confirmed", actor=USER)
    r = run(root)
    with pytest.raises(CustomerGroupingInvalid, match="CUST-0002, merged into another"):
        customer_groups.decide(r, "acme", [1], "confirmed", actor=USER)


def test_groups_are_masked_and_count_only_once_confirmed(root: Path) -> None:
    assert customer_groups.propose(run(root), "acme", heron()) == 2
    rows = customer_groups.list_groups(run(root), "acme", True)
    assert [(r["customer"], r["group_token"], r["others"]) for r in rows] == [
        ("CUST-0003", "GROUP-0001", ["CUST-0004"]),
        ("CUST-0004", "GROUP-0001", ["CUST-0003"]),
    ]
    stored = query(root, "SELECT kind, real_value FROM mask_values WHERE token = 'GROUP-0001'")
    assert stored == [{"kind": "group", "real_value": GROUP_NAME}]
    assert fy25_core(root, "group_concentration")["customers"] == 4
    assert fy25_core(root, "customer_concentration")["group_top1_share"] is None

    ids = [r["group_link_id"] for r in rows]
    customer_groups.decide(run(root), "acme", ids, "confirmed", actor=USER)
    grouped = fy25_core(root, "group_concentration")
    assert (grouped["customers"], grouped["top1_revenue"]) == (3, D("450000.00"))
    assert grouped["top1_share"] == D("0.391304")
    alone = fy25_core(root, "customer_concentration")
    assert alone["group_top1_share"] == D("0.391304")
    assert alone["top1_revenue"] == D("400000.00")
    assert fy25_core(root, "customer_concentration")["customers"] == 4


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"reason": "parent is heron holdings ltd"}, "names a masked name"),
        ({"source": "Bluefin Retail Pvt Ltd contract"}, "names a masked name"),
        ({"customer": "Heron Foods Pvt Ltd"}, "it is not a customer"),
        ({"group": "GROUP-0009"}, "fin has no group GROUP-0009"),
        ({"confidence": 2}, "confidence must be from 0 to 1"),
        ({"group": " "}, "'group' must be text"),
    ],
)
def test_a_bad_group_proposal_stores_nothing(
    root: Path, change: dict[str, Any], message: str
) -> None:
    proposals, r = [heron()[0], heron()[1] | change], run(root)
    with pytest.raises(CustomerGroupingInvalid, match=message) as raised:
        customer_groups.propose(r, "acme", proposals)
    assert "Heron Foods" not in str(raised.value)
    assert query(root, "SELECT * FROM customer_groups") == []


def test_a_merged_away_customer_cannot_be_grouped(root: Path) -> None:
    customer_merges.find_duplicates(run(root), "acme")
    customer_merges.decide(run(root), "acme", [1], "confirmed", actor=USER)
    proposal, r = heron()[0] | {"customer": "CUST-0002"}, run(root)
    with pytest.raises(CustomerGroupingInvalid, match="CUST-0002 is merged into CUST-0001"):
        customer_groups.propose(r, "acme", [proposal])


def test_the_trail_marks_new_and_lapsed_customers(root: Path) -> None:
    rows = query(root, "SELECT customer, period, rank, mark FROM top_customer_trail")
    trail = {(r["customer"], r["period"]): (r["rank"], r["mark"]) for r in rows}
    assert trail[("CUST-0001", "FY23")] == (1, None)
    assert trail[("CUST-0002", "FY25")] == (2, "new")
    assert trail[("CUST-0004", "FY24")] == (None, "lapsed")
    assert trail[("CUST-0004", "FY25")] == (4, "new")
    assert trail[("CUST-0005", "FY25")] == (None, "lapsed")
    assert len(rows) == 15


def test_a_year_with_no_comparable_prior_marks_no_customer_new(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE fiscal_periods SET prior = NULL WHERE period = 'FY25'")

    rows = query(root, "SELECT customer, period, rank, mark FROM top_customer_trail")

    trail = {(r["customer"], r["period"]): (r["rank"], r["mark"]) for r in rows}
    assert trail[("CUST-0002", "FY25")] == (2, None)
    assert trail[("CUST-0005", "FY25")] == (None, None)
    assert trail[("CUST-0004", "FY24")] == (None, "lapsed")


def test_the_trail_follows_the_top_customers_rule(root: Path) -> None:
    new = NewEntry("Top one", "follow only the largest customer", "customers", "acme",
                   "top_customers", "1", date="2026-12-01")  # fmt: skip
    assert playbook_services.add_entry(root, new, via="cli", actor=USER).ok

    rows = query(root, "SELECT customer, period, rank FROM top_customer_trail")

    assert [(r["customer"], r["period"], r["rank"]) for r in rows] == [
        ("CUST-0001", "FY23", 1),
        ("CUST-0001", "FY24", 1),
        ("CUST-0001", "FY25", 1),
    ]


def profile(root: Path, bands: list[str]) -> dict[tuple[str, str], dict[str, Any]]:
    with connect(company_db_path(root, "acme"), write=True, rules=False) as con:
        con.execute(
            "UPDATE rule_values SET value = ? WHERE rule = 'size_bands'", [",".join(bands) or None]
        )
        rows = fetch_dicts(con, "SELECT * FROM customer_profile() WHERE period = 'FY25'")
    return {(r["dimension"], r["bucket"]): r for r in rows}


def test_the_profile_bands_tenure_cross_sell_and_location(root: Path) -> None:
    found = profile(root, ["150000", "400000"])
    band = found[("size_band", "150000 to below 400000")]
    assert (band["customers"], band["revenue"]) == (3, D("750000.00"))
    assert found[("size_band", "400000 and above")]["customers"] == 1
    every = found[("tenure", "billed every year (3 of 3)")]
    assert (every["customers"], every["left_censored"]) == (1, 1)
    two = found[("tenure", "2 of 3 years")]
    assert (two["customers"], two["left_censored"]) == (2, 1)
    cross = found[("cross_sell", "two or more product lines")]
    assert (cross["customers"], cross["customer_share"]) == (1, D("0.25"))
    assert found[("location", "Mumbai")]["revenue"] == D("700000.00")
    assert found[("location", "not given")]["customers"] == 1
    assert found[("location", "Pune")]["revenue"] == D("150000.00")
    assert {r["class"] for r in found.values()} == {"confirmed"}


def test_no_size_band_rows_without_bands(root: Path) -> None:
    assert not [key for key in profile(root, []) if key[0] == "size_band"]


def test_no_real_name_reaches_any_output(root: Path) -> None:
    printed = cli(root, ["customers", "duplicates", "acme"])
    printed += cli(root, ["customers", "group", "acme", str(groups_file(root, heron()))])
    printed += cli(root, ["review", "list", "acme", "--merges"])
    printed += cli(root, ["review", "list", "acme", "--groups"])
    printed += cli(root, ["customers", "group", "acme"])
    printed += cli(root, ["review", "confirm", "acme", "1", "2", "--groups"])
    printed += cli(root, ["analytics", "acme", "--full"])
    assert "CUST-0002 into CUST-0001" in printed
    assert "GROUP-0001" in printed
    assert "as if the customer merges waiting for the user were confirmed" in printed
    lowered = printed.casefold()
    for real in [*(name for name, _ in NAMES.values()), GROUP_NAME, "bluefin", "heron"]:
        assert real.casefold() not in lowered, real

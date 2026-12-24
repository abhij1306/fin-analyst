"""Gate G2 after the owner's decision of 2026-12-23: the bank lines against the bank ledger, the
registers against the reported figures, small differences in total, one query for a whole
reconciliation, and an approval kept when unchanged data is compared again. Rows are inserted
directly, on the answer key's data folder of tests/unit/test_diligence_bank_match.py."""

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook

from fin.audit.errors import (
    DiligenceChangeRefused,
    FddFindingInvalid,
    InvalidMapping,
    ReconItemNotQueryable,
)
from fin.db.conn import connect
from fin.diligence import gates, ledgers, queries
from fin.diligence.adjustments import Evidence, format_adjustment, propose
from fin.diligence.engagement import require_open
from fin.diligence.evidence import TYPED, checked
from fin.diligence.export_data import Unmasker, approved_issues
from fin.diligence.export_xlsx import _issue_sheet, loaded_files, source_marks
from fin.diligence.open_items import evidence_withdrawn
from fin.fdd import findings
from fin.paths import company_db_path
from fin.playbook import values
from fin.reconcile import bank_match, items, reported, run_new, store
from fin.reconcile.base import Computed, make_line
from fin.reconcile.items import raise_from_items
from fin.reconcile.postings import Doc, pairs
from fin.reconcile.registers import SALES
from fin.reconcile.totals import totals
from tests.helpers import run, set_rule
from tests.unit.test_diligence_bank_match import BANK, LV, REG, build

BOOKED = [
    (10, date(2024, 5, 18), 120000),
    (11, date(2024, 5, 25), 80000),
    (12, date(2024, 6, 10), 55000),
    (13, date(2024, 7, 1), 95000),
    (14, date(2024, 9, 9), 400000),
]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """The key's four of five rupee receipts are booked (one two days before the bank); the bank's
    250,000 is not, and an entry of 400,000 is not in the bank."""
    root = build(tmp_path / "data")
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO ledger_accounts (ledger, status, account, statement, side, run_id, "
            "changed_at) VALUES ('Axis Bank', 'confirmed', 'cash', 'balance_sheet', 1, 'r0', now())"
        )
        for row, day, amount in BOOKED:
            con.execute(
                'INSERT INTO ledger_entries (file_id, sheet, "row", ledger, entry_date, '
                "particulars, voucher_type, voucher_no, debit, credit, run_id) "
                "VALUES (?, 'L', ?, 'Axis Bank', ?, 'x', 'Receipt', ?, ?, 0, 'r0')",
                [LV, row, day, str(row), amount],
            )
    return root


def go(root: Path, name: str) -> list[dict[str, Any]]:
    [result] = run_new(run(root), "acme", name, None)
    return result["lines"]


def write(root: Path, sql: str, params: list[Any] | None = None) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(sql, params or [])


def g2(root: Path) -> dict[str, Any]:
    with connect(company_db_path(root, "acme")) as con:
        return gates.evaluate(gates.context(con, root, "acme"))[1]


def raise_all(root: Path, name: str, party: str | None = None) -> dict[str, Any]:
    return raise_from_items(run(root), "acme", [], "Please explain.", (name, "FY25", party))[0]


def test_bank_lines_are_paired_with_the_bank_ledger_and_only_the_rest_is_asked(root: Path) -> None:
    lines = go(root, "bank_vs_ledger")

    [account] = [x for x in lines if x["level"] == "account"]
    assert account["note"].startswith("4 of 5 bank lines and 4 of 5 entries agree")
    assert [(x["kind"], x["difference"], x["needs_query"]) for x in lines if x["level"] == "bank"
            ] == [("left_only", D(250000), True), ("right_only", D(-400000), True)]  # fmt: skip
    assert [x["line_date"] for x in lines if x["level"] == "bank"] == [
        date(2024, 8, 1),
        date(2024, 9, 9),
    ]


def test_a_cheque_past_the_window_is_not_paired(root: Path) -> None:
    write(root, "UPDATE ledger_entries SET entry_date = DATE '2024-05-01' WHERE \"row\" = 10")

    lines = go(root, "bank_vs_ledger")

    assert len([x for x in lines if x["level"] == "bank"]) == 4


def test_a_payroll_paid_in_one_debit_is_paired_with_its_entries_of_the_day(root: Path) -> None:
    write(root, 'UPDATE ledger_entries SET debit = 150000 WHERE "row" = 14')
    write(root, "UPDATE ledger_entries SET entry_date = DATE '2024-08-01' WHERE \"row\" = 14")
    write(
        root,
        'INSERT INTO ledger_entries (file_id, sheet, "row", ledger, entry_date, particulars, '
        "voucher_type, voucher_no, debit, credit, run_id) VALUES (?, 'L', 15, 'Axis Bank', "
        "DATE '2024-08-01', 'x', 'Receipt', '15', 100000, 0, 'r0')",
        [LV],
    )

    assert [x for x in go(root, "bank_vs_ledger") if x["level"] == "bank"] == []


def test_an_account_no_ledger_agrees_with_is_one_line_until_the_user_names_it(root: Path) -> None:
    write(root, "UPDATE ledger_entries SET debit = debit + 7 WHERE ledger = 'Axis Bank'")
    write(
        root,
        "INSERT INTO ledger_accounts (ledger, status, account, statement, side, run_id, "
        "changed_at) VALUES ('Petty', 'confirmed', 'cash', 'balance_sheet', 1, 'r0', now())",
    )
    write(
        root,
        'INSERT INTO ledger_entries (file_id, sheet, "row", ledger, entry_date, particulars, '
        "voucher_type, voucher_no, debit, credit, run_id) VALUES (?, 'L', 16, 'Petty', "
        "DATE '2024-08-01', 'x', 'Receipt', '16', 5, 0, 'r0')",
        [LV],
    )

    [line] = [x for x in go(root, "bank_vs_ledger") if x["level"] == "bank"]
    assert line["needs_query"]
    assert "bank_ledgers" in line["note"]

    set_rule(root, "acme", "bank_ledgers", f"{line['key']}=Axis Bank")
    lines = go(root, "bank_vs_ledger")
    assert [x["ledger"] for x in lines if x["level"] == "account"] == ["Axis Bank"]


def test_g2_waits_for_the_bank_lines_and_one_query_clears_them(root: Path) -> None:
    go(root, "bank_vs_ledger")
    waiting = [x["text"] for x in g2(root)["checklist"] if not x["ok"]]
    assert any("fin query raise acme --recon bank_vs_ledger --period FY25" in t for t in waiting)

    query = raise_all(root, "bank_vs_ledger")

    assert query["amount"] == D(650000)
    [said] = [x for x in g2(root)["checklist"] if "bank_vs_ledger" in x["text"]]
    assert said["ok"]
    assert "2 lines in 1 query" in said["text"]
    with pytest.raises(ReconItemNotQueryable, match="no line waiting"):
        raise_all(root, "bank_vs_ledger")


def test_comparing_unchanged_data_again_keeps_g2s_inputs_and_changed_data_does_not(
    root: Path,
) -> None:
    go(root, "bank_vs_ledger")
    raise_all(root, "bank_vs_ledger")
    before = g2(root)["input_hash"]

    go(root, "bank_vs_ledger")
    assert g2(root)["input_hash"] == before

    write(root, 'UPDATE ledger_entries SET debit = 400001 WHERE "row" = 14')
    go(root, "bank_vs_ledger")
    assert g2(root)["input_hash"] != before


def test_a_query_whose_line_changed_is_not_live_evidence(root: Path) -> None:
    go(root, "bank_vs_ledger")
    query = raise_all(root, "bank_vs_ledger")
    row = propose(
        run(root), "acme", period="FY25", scope="standalone", category="normalisation",
        view="both", description="d", amount=D(-5), evidence=Evidence(query_id=query["query_id"]),
    )  # fmt: skip
    assert "(lowers EBITDA)" in format_adjustment(row)
    write(root, "UPDATE adjustments SET status = 'accepted'")
    with connect(company_db_path(root, "acme")) as con:
        assert evidence_withdrawn(con, 1) == []
    go(root, "bank_vs_ledger")
    with connect(company_db_path(root, "acme")) as con:
        assert evidence_withdrawn(con, 1) == []

    write(root, 'UPDATE ledger_entries SET debit = 400001 WHERE "row" = 14')
    go(root, "bank_vs_ledger")

    with connect(company_db_path(root, "acme")) as con:
        assert evidence_withdrawn(con, 1) == [row["adj_id"]]


def test_an_fdd_finding_links_only_the_latest_run(root: Path) -> None:
    go(root, "bank_vs_ledger")
    go(root, "bank_vs_ledger")
    fields = {
        "area": "other", "impact_type": "none", "severity": "low", "deal_consideration": "none",
        "title": "Bank", "observation": "Open lines.", "implication": "To confirm.",
        "recon_id": 1, "evidence": "the run",
    }  # fmt: skip

    with pytest.raises(FddFindingInvalid, match="#1 was run again since: link #2"):
        findings.propose(run(root), "acme", fields)
    assert findings.propose(run(root), "acme", fields | {"recon_id": 2})["recon_id"] == 2


def test_a_source_that_is_not_loaded_says_it_is_as_typed(root: Path) -> None:
    with connect(company_db_path(root, "acme")) as con:
        assert checked(con, root, 1, "nofile.xlsx Nowhere!Z9") == f"nofile.xlsx Nowhere!Z9 {TYPED}"
        assert checked(con, root, 1, "bank1.xlsx page 3") == "bank1.xlsx page 3"
        assert checked(con, root, 1, "revenue_split FY25") == "revenue_split FY25"
        assert checked(con, root, 1, "notes from the call") == f"notes from the call {TYPED}"


def test_a_cell_no_sheet_can_have_is_as_typed(root: Path) -> None:
    book = Workbook()
    book.active.title = "S"  # type: ignore[union-attr]
    book.save(root / "typed.xlsx")
    write(root, "UPDATE source_files SET archive_path = 'typed.xlsx' WHERE file_id = ?", [BANK])

    with connect(company_db_path(root, "acme")) as con:
        assert checked(con, root, 1, "bank1.xlsx S!note12") == f"bank1.xlsx S!note12 {TYPED}"


def test_an_approved_query_is_answered_with_the_users_explanation_without_being_sent(
    root: Path,
) -> None:
    go(root, "bank_vs_ledger")
    query_id = raise_all(root, "bank_vs_ledger")["query_id"]
    with pytest.raises(DiligenceChangeRefused):
        queries.set_status(run(root), "acme", [query_id], "answered", answer="known")
    queries.set_status(run(root), "acme", [query_id], "approved")
    queries.set_status(run(root), "acme", [query_id], "answered", answer="known")
    [closed] = queries.set_status(run(root), "acme", [query_id], "closed")
    assert closed["status"] == "closed"


def test_the_two_sides_of_a_query_are_not_one_amount(root: Path) -> None:
    go(root, "bank_vs_ledger")
    query_id = raise_all(root, "bank_vs_ledger")["query_id"]
    queries.set_status(run(root), "acme", [query_id], "approved")

    with connect(company_db_path(root, "acme")) as con:
        [issue] = approved_issues(con, "acme", require_open(con, "acme"))

    assert issue.amount is None
    assert {(k["label"], k["value"]) for k in issue.kinds} == {
        ("only in the bank", D(250000)),
        ("only in the books", D(400000)),
    }


def fact(root: Path, account: str, value: int, year: int = 25) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO documents (doc_id, file_name, sha256, version, fiscal_year, scope, "
            "status, archive_path, run_id, ingested_at) VALUES (1, 'fs.xlsx', 'x', 1, 'FY25', "
            "'standalone', 'loaded', 'x', 'r0', now()) ON CONFLICT DO NOTHING"
        )
        [(raw_id,)] = con.execute("SELECT count(*) + 1 FROM raw_values").fetchall()
        con.execute(
            "INSERT INTO raw_values (raw_id, doc_id, sheet, cell, statement, section, raw_label, "
            "raw_value_text, raw_unit, rupees_per_unit, run_id) VALUES (?, 1, 'PL', ?, "
            "'profit_and_loss', '', ?, '', '', 1, 'r0')",
            [raw_id, f"C{raw_id}", account],
        )
        con.execute(
            "INSERT INTO facts (raw_id, doc_id, account, fiscal_year, period_end, scope, value, "
            "confirmed, run_id, period, period_months) VALUES ($1, 1, $2, $3, "
            "$4, 'standalone', $5, true, 'r0', $3, 12)",
            [raw_id, account, f"FY{year}", date(2000 + year, 3, 31), value],
        )


def test_the_sales_register_is_compared_with_the_reported_revenue(root: Path) -> None:
    fact(root, "revenue", 1000000)

    [line] = go(root, "sales_register_vs_statements")

    assert (line["left_amount"], line["right_amount"], line["needs_query"]) == (
        D(965000), D(1000000), False,
    )  # fmt: skip
    assert "credit notes, other operating income" in line["note"]
    write(root, "UPDATE facts SET value = 1100000")
    assert any("sales_register_vs_statements" in x["text"] for x in g2(root)["checklist"])
    [line] = go(root, "sales_register_vs_statements")
    assert (line["difference"], line["needs_query"]) == (D(-135000), True)
    raise_all(root, "sales_register_vs_statements")
    [said] = [x for x in g2(root)["checklist"] if "sales_register_vs_statements" in x["text"]]
    assert said["ok"]


def test_ledgers_inferred_from_the_amounts_do_not_reduce_the_difference(root: Path) -> None:
    fact(root, "revenue", 765000)
    write(
        root,
        "INSERT INTO ledger_accounts (ledger, status, account, run_id, changed_at) "
        "VALUES ('Scrap Sales', 'confirmed', 'other_income', 'r', now())",
    )
    write(
        root,
        "INSERT INTO source_files VALUES (90, 1, 'trial_balance', 'tb.xlsx', 'x', 'a', 'FY25', "
        "'2024-04-01', '2025-03-31', 'audited', 'p', 'loaded', NULL, 'r', now(), NULL, NULL)",
    )
    write(
        root,
        "INSERT INTO trial_balance VALUES (90, 'TB', 2, 'FY25', 'ledger', NULL, NULL, "
        "'Scrap Sales', 0, 200000, 'r', NULL, NULL)",
    )

    line, cause = go(root, "sales_register_vs_statements")

    assert (line["right_amount"], line["difference"], line["needs_query"]) == (
        D(765000), D(200000), True,
    )  # fmt: skip
    assert "may be: in the register, not in revenue: Scrap Sales ₹200,000.00" in line["note"]
    assert "inferred from the amounts" in line["note"]
    assert (cause["level"], cause["needs_query"]) == ("cause", False)
    [said] = [x for x in g2(root)["checklist"] if "sales_register_vs_statements" in x["text"]]
    assert not said["ok"]


def test_materials_consumed_are_not_compared_without_the_stock_of_both_years(root: Path) -> None:
    write(
        root,
        'INSERT INTO register_lines (file_id, sheet, "row", kind, vendor, invoice_no, '
        "invoice_date, amount, currency, amount_inr, run_id) VALUES (?, 'P', 5, 'purchase', "
        "'VEND-0001', 'P-1', DATE '2024-06-01', 900000, 'INR', 900000, 'r0')",
        [REG],
    )
    fact(root, "cost_of_materials", 400000)

    [line] = go(root, "purchase_register_vs_statements")

    assert (line["kind"], line["needs_query"]) == ("not_reconciled", False)
    assert "stock" in line["note"]


def test_the_opening_stock_is_of_the_year_just_before_not_the_engagements_last(root: Path) -> None:
    write(root, "UPDATE engagement SET periods = 'FY23,FY25'")
    fact(root, "raw_materials", 90000)
    fact(root, "raw_materials", 10000, 23)
    with connect(company_db_path(root, "acme")) as con:
        assert reported._stock_change(con, "FY25") is None
    fact(root, "raw_materials", 40000, 24)
    with connect(company_db_path(root, "acme")) as con:
        assert reported._stock_change(con, "FY25") == D(50000)


def save_small(root: Path, threshold: int) -> list[dict[str, Any]]:
    """A run of two small lines only in the bank and two only in the books that cancel."""
    lines = [
        make_line("bank", "a", D(60), None, "bank1.xlsx S!2", None),
        make_line("bank", "b", D(50), None, "bank1.xlsx S!3", None),
        make_line("bank", "c", None, D(55), None, "ledger_vouchers4.xlsx L!10"),
        make_line("bank", "d", None, D(55), None, "ledger_vouchers4.xlsx L!11"),
    ]
    path = company_db_path(root, "acme")
    with pytest.MonkeyPatch.context() as patch, connect(path, write=True) as con:
        patch.setattr(values, "query_threshold", lambda _: D(threshold))
        opened = require_open(con, "acme")
        computed = Computed(lines, None, None)
        saved = store.save(run(root), con, opened, "bank_vs_ledger", "FY25", computed, total=True)
    return saved["lines"]


def test_small_differences_that_cancel_are_asked_and_exported_with_their_lines(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert len(save_small(root, 111)) == 4
    assert len(save_small(root, 0)) == 4
    total = save_small(root, 100)[-1]
    assert (total["level"], total["kind"], total["needs_query"]) == ("total", "difference", True)
    with connect(company_db_path(root, "acme")) as con:
        latest = store.latest_run(con, 1, "bank_vs_ledger", "FY25")
    assert latest is not None
    monkeypatch.setattr(items, "current_hash", lambda *_: latest[1])
    query, _ = raise_from_items(run(root), "acme", [total["item_id"]], "Please explain.")
    queries.set_status(run(root), "acme", [query["query_id"]], "approved")

    with connect(company_db_path(root, "acme")) as con:
        [issue] = approved_issues(con, "acme", require_open(con, "acme"))
        files = loaded_files(con, 1)

    assert [x["key"] for x in issue.small] == ["a", "b", "c", "d"]
    assert [k["count"] for k in issue.kinds] == [1]
    marked = {key: sorted(rows) for key, rows in source_marks([issue], files).items()}
    assert marked == {(BANK, "S"): [2, 3], (LV, "L"): [10, 11]}
    book = Workbook()
    with connect(company_db_path(root, "acme")) as con:
        _issue_sheet(book, issue, Unmasker(con))
    assert [r[4].value for r in book.worksheets[-1].iter_rows(min_row=8)] == ["a", "b", "c", "d"]


def test_small_differences_one_way_need_one_query_for_their_total(root: Path) -> None:
    write(
        root,
        'UPDATE bank_lines SET credit = credit + 60000 WHERE file_id = ? AND "row" IN (4, 5)',
        [BANK],
    )
    write(root, 'UPDATE ledger_entries SET debit = 1 WHERE "row" IN (12, 13)')
    write(root, 'DELETE FROM ledger_entries WHERE "row" = 14')
    write(root, 'DELETE FROM bank_lines WHERE file_id = ? AND "row" = 6', [BANK])
    set_rule(root, "acme", "query_threshold", "160000")

    lines = go(root, "bank_vs_ledger")

    [total] = [x for x in lines if x["level"] == "total"]
    assert not [x for x in lines if x["level"] == "bank" and x["needs_query"]]
    assert (total["difference"], total["needs_query"]) == (D(269998), True)
    counted = totals(lines)
    assert counted is not None
    assert counted["differences"] == D(270002)
    raise_all(root, "bank_vs_ledger")
    [said] = [x for x in g2(root)["checklist"] if "bank_vs_ledger" in x["text"]]
    assert said["ok"]


def receipt(n: int, party: str | None, day: int, amount: str, text: str) -> bank_match.Receipt:
    return bank_match.Receipt((1, "b", n), date(2024, 6, day), "INR", D(amount), party, text)


def invoice(n: int, party: str, day: int, amount: str, number: str) -> bank_match.Invoice:
    value = D(amount)
    return bank_match.Invoice(
        (2, "s", n), date(2024, 5, day), "INR", value, value, party, number, value * 18 / 100
    )


@pytest.mark.parametrize(("paid", "kind"), [
    ("118000.60", "matched"), ("116000", "tds"), ("108000", "tds"), ("118002", None),
])  # fmt: skip
def test_a_receipt_agrees_to_a_rupee_or_less_a_tds_rate(paid: str, kind: str | None) -> None:
    groups = bank_match.match(
        [receipt(1, "C1", 5, paid, "NEFT")], [invoice(1, "C1", 2, "100000", "I-1")], 60
    )
    assert [g.terms.kind for g in groups if g.terms] == ([kind] if kind else [])


def test_a_bulk_receipt_pays_the_partys_only_run_of_invoices_that_adds_up() -> None:
    invoices = [
        invoice(n, "C1", n, a, f"I-{n}") for n, a in enumerate(("10000", "25000", "7000"), 1)
    ]

    [group] = bank_match.match([receipt(1, "C1", 5, "37760", "RTGS")], invoices, 60)

    assert (group.pass_name, [i.number for i in group.invoices]) == ("party_oldest", ["I-2", "I-3"])
    twice = [*invoices, invoice(4, "C1", 4, "25000", "I-4")]
    assert bank_match.match([receipt(1, "C1", 5, "37760", "RTGS")], twice, 60) == []


def test_a_number_of_digits_alone_needs_the_party_or_the_amount() -> None:
    invoices = [invoice(1, "C1", 2, "5000", "24"), invoice(2, "C2", 2, "7000", "25")]

    assert bank_match.match([receipt(1, None, 5, "100", "FY 24-25 ADVANCE")], invoices, 60) == []
    [group] = bank_match.match([receipt(1, "C1", 5, "100", "BILL 24")], invoices, 60)
    assert [i.number for i in group.invoices] == ["24"]


def test_receipts_of_two_currencies_that_name_one_invoice_are_not_added_up() -> None:
    usd = replace(invoice(1, "C1", 2, "80000", "INV-9"), currency="USD", amount=D(1000))
    rupees = receipt(1, "C1", 5, "40000", "INV-9")
    dollars = replace(receipt(2, "C1", 6, "500", "INV-9"), currency="USD")

    assert bank_match.match([rupees, dollars], [usd], 60) == []


def test_a_receipt_the_bank_took_back_pays_nothing(root: Path) -> None:
    write(
        root,
        'INSERT INTO bank_lines (file_id, sheet, page, "row", bank, account, currency, txn_date, '
        "remarks, reference, debit, credit, balance, run_id) VALUES (?, 'S', NULL, 20, 'axis', "
        "'111', 'INR', DATE '2024-05-22', 'RETURN ORCHID SYSTEMS PVT LTD', NULL, 120000, 0, NULL, "
        "'r0')",
        [BANK],
    )

    lines = {x["key"]: x for x in go(root, "bank_vs_invoices")}

    assert lines["INV-1001"]["kind"] == "right_only"
    back = lines["bank1.xlsx S!2"]
    assert (back["kind"], back["needs_query"]) == ("left_only", False)
    assert back["note"] == "taken back by the bank: bank1.xlsx S!20"


def doc(number: str, party: str, day: date, amount: int) -> Doc:
    found = Doc(number, party, day, number)
    found.add(party, day, D(amount), ("f", "s", 1))
    return found


def test_a_register_line_is_not_paired_with_a_voucher_months_away() -> None:
    far = [doc("OLD-55", "C1", date(2025, 3, 25), 900000)]
    near = [doc("OLD-55", "C1", date(2024, 5, 25), 900000)]
    line = [doc("ZT-18", "C1", date(2024, 4, 20), 900000)]

    assert not any(pair[1] for pair in pairs(line, far, SALES, 60) if pair[0] is line[0])
    assert any(pair[1] for pair in pairs(line, near, SALES, 60) if pair[0] is line[0])


def test_a_proposal_for_a_group_is_one_for_each_ledger_still_to_decide(root: Path) -> None:
    for name in ("Orchid", "Lotus", "Banyan"):
        write(
            root,
            "INSERT INTO ledger_accounts (ledger, group_name, status, run_id, changed_at) "
            "VALUES (?, 'Sundry Debtors', ?, 'r0', now())",
            [name, "rejected" if name == "Lotus" else "pending"],
        )
    said = {"confidence": 0.9, "reason": "its group"}
    proposals = [
        {"group": "Sundry Debtors", "account": "trade_receivables", **said},
        {"ledger": "Banyan", "account": "trade_payables", **said},
    ]

    assert ledgers.propose(run(root), "acme", proposals) == 3
    found = {
        r["ledger"]: (r["status"], r["account"]) for r in ledgers.list_ledgers(run(root), "acme")
    }
    assert found["Orchid"] == found["Lotus"] == ("proposed", "trade_receivables")
    assert found["Banyan"] == ("proposed", "trade_payables")
    with pytest.raises(
        InvalidMapping, match="no ledger of the group 'Nowhere' waits for an account"
    ):
        ledgers.propose(run(root), "acme", [{"group": "Nowhere", "account": "cash", **said}])

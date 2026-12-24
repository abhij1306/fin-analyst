"""The tax readings (SPEC-22 item 14): Form 26AS and tax audit report rows are read and refused
like any disclosure reading, 26AS is compared with the confirmed TDS ledgers, a clause 23 payment
is its own rpt_vs_books line and a related party, and neither shows as an FDD report schedule."""

from datetime import date
from pathlib import Path

import pytest

from fin.audit.errors import DisclosureReadingInvalid
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.disclosures import load
from fin.disclosures.data import section_data
from fin.disclosures.reading import read_rows
from fin.disclosures.rpt import rpt_vs_books
from fin.paths import company_db_path
from tests.helpers import run as fin_run
from tests.request_fixtures import disclosure, execute, make_root, source

COLUMNS = "kind,period,counterparty,nature,amount,section,quarter,audit_item,books,ledger,page"
ADVISER, FEES = "Synthetic Advisers LLP", "Consultancy Fees"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_root(tmp_path_factory.mktemp("template"))


def reading(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "reading.csv"
    path.write_text("\n".join([COLUMNS, *lines]) + "\n", encoding="utf-8")
    return path


def test_tax_rows_are_read_with_their_quarter_and_audit_item(tmp_path: Path) -> None:
    rows = read_rows(reading(
        tmp_path,
        "tds_credit,FY25,Customer One,TDS deducted,1000,194J,q2,,,,1",
        f"tax_audit_item,FY25,{ADVISER},40A(2)(b) payment,600000,Clause 23,,"
        f"related_party_payment,debit,{FEES},2",
        "tax_audit_item,FY25,,PF paid late,48000,Clause 26,,statutory_due,,,3",
    ), ["FY24", "FY25"])  # fmt: skip

    assert [r["quarter"] for r in rows] == ["Q2", None, None]
    assert [r["audit_item"] for r in rows] == [None, "related_party_payment", "statutory_due"]


def test_a_tax_row_without_what_it_needs_is_refused(tmp_path: Path) -> None:
    path = reading(
        tmp_path,
        "tds_credit,FY25,Customer One,TDS deducted,1000,194J,,,,,1",
        "tds_credit,FY25,Customer One,TDS deducted,1000,194J,Q5,,,,1",
        "tax_audit_item,FY25,,PF paid late,48000,,,,,,3",
        "guarantee,FY25,,Bank guarantee,5,,Q1,,,,1",
        "tax_audit_item,FY25,,PF paid late,48000,,,statutory_due,debit,,3",
    )

    with pytest.raises(DisclosureReadingInvalid) as refused:
        read_rows(path, ["FY25"])

    message = str(refused.value)
    assert "line 2: a tds_credit row needs a quarter" in message
    assert "line 3: quarter is one of Q1" in message
    assert "line 4: audit_item goes with tax_audit_item rows" in message
    assert "line 5: quarter is one of" in message
    assert "line 6: books applies to" in message


def test_26as_credits_sit_beside_the_confirmed_tds_ledgers(root: Path) -> None:
    for quarter, amount in (("Q1", 1000), ("Q2", 1500)):
        disclosure(root, "tds_credit", "FY25", counterparty="CUST-0001", amount=amount,
                   section="194J", quarter=quarter)  # fmt: skip
    r = Run("test", {}, root)
    [alone] = load.tds_credits(r, "acme")
    assert (alone["credits"], alone["ledger_balance"], alone["class"]) == (2500, None, "management")
    assert "no ledger confirmed as tds" in load.format_tds([alone])
    assert "(management)" in load.format_tds([alone])

    tb = source(root, "trial_balance", "FY25", "tb25.xlsx")
    execute(root, "INSERT INTO trial_balance VALUES (?, 'TB', 5, 'FY25', 'ledger', "
            "'Current Assets', NULL, 'TDS Receivable', 2000, 0, 'r0', NULL, NULL)",
            [tb])  # fmt: skip
    execute(root, "INSERT INTO tax_ledgers (ledger, status, tax_class, run_id, changed_at) VALUES "
            "('TDS Receivable', 'confirmed', 'tds', 'r0', now())")  # fmt: skip
    [both] = load.tds_credits(r, "acme")

    assert (both["credits"], both["ledger_balance"], both["difference"]) == (2500, 2000, 500)
    assert load.format_tds([both]).endswith("difference \N{INDIAN RUPEE SIGN}500.00")


def test_a_clause_23_payment_is_its_own_rpt_line_and_a_related_party(root: Path) -> None:
    disclosure(root, "tax_audit_item", "FY25", counterparty=ADVISER, amount=600000,
               audit_item="related_party_payment", books="debit", ledger=FEES)  # fmt: skip
    disclosure(root, "tax_audit_item", "FY25", amount=48000, audit_item="statutory_due")
    lv = source(root, "ledger_vouchers", "FY25", "lv25.xlsx")
    execute(root, "INSERT INTO ledger_entries VALUES (?, 'LV', 5, ?, ?, 'x', 'Journal', '1', "
            "600000, 0, 'r0', NULL, NULL)", [lv, FEES, date(2024, 6, 30)])  # fmt: skip

    with connect(company_db_path(root, "acme")) as con:
        engagement = fetch_dicts(con, "SELECT * FROM engagement")[0]
        [line] = rpt_vs_books(con, "acme", engagement, "FY25").lines
        parties = fetch_dicts(con, "SELECT * FROM related_parties")
        schedules = section_data(con, 1)["schedules"]

    assert line["key"] == f"{ADVISER} debit {FEES} (tax audit report)"
    assert (line["left_amount"], line["right_amount"], line["difference"]) == (600000, 600000, 0)
    assert [p["party"] for p in parties] == [ADVISER]
    assert "tax_audit_item" not in schedules
    assert "tds_credit" not in schedules


def form_26as(folder: Path, name: str = "26AS AY25-26.csv", tax: str = "Tax Deducted") -> Path:
    path = folder / name
    path.write_text(
        f"Form 26AS\nSr,Name of Deductor,Section,Total Amount Paid,{tax},TDS Deposited\n"
        "1,Customer One,194J,10000,1000,1000\n2,Sable Bank,194A,5000,500,500\n"
        "TOTAL,,,,1500,1500\n",
        encoding="utf-8",
    )
    return path


def test_a_form_26as_table_is_read_by_its_headers(root: Path, tmp_path: Path) -> None:
    path = form_26as(tmp_path)
    load.load(fin_run(root), "acme", path)
    rows = load.load(fin_run(root), "acme", path)

    assert [(r["period"], r["section"], r["amount"], r["read_by"]) for r in rows] == [
        ("FY25", "194J", 1000, "fin"),
        ("FY25", "194A", 500, "fin"),
    ]
    [credit] = load.tds_credits(fin_run(root), "acme")
    assert (credit["credits"], credit["entries"], credit["source"]) == (1500, 2, path.name)
    assert credit["class_basis"] == "Form 26AS as filed"


@pytest.mark.parametrize(
    ("name", "tax", "said"),
    [
        ("26AS.csv", "Tax Deducted", "no one assessment year"),
        ("26AS AY19-20.csv", "Tax Deducted", "no one assessment year"),
        ("26AS AY25-26.csv", "Remarks", "no table with a deductor"),
    ],
)
def test_a_26as_fin_cannot_read_asks_for_a_reading(
    root: Path, tmp_path: Path, name: str, tax: str, said: str
) -> None:
    with pytest.raises(DisclosureReadingInvalid, match=said):
        load.load(fin_run(root), "acme", form_26as(tmp_path, name, tax))


def test_a_26as_subtotal_is_not_a_deductor_and_a_figure_in_words_is_refused(
    root: Path, tmp_path: Path
) -> None:
    path = form_26as(tmp_path)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("2,Sable", ",Total,,10000,1000,1000\n2,Sable"), encoding="utf-8")
    rows = load.load(fin_run(root), "acme", path)
    assert [r["amount"] for r in rows] == [1000, 500]

    path.write_text(text.replace("5000,500,500", "5000,five,500"), encoding="utf-8")
    with pytest.raises(DisclosureReadingInvalid, match="row!4: the tax deducted is not a number"):
        load.load(fin_run(root), "acme", path)


def test_a_26as_names_the_deductor_not_its_tan_and_refuses_a_row_with_no_name(
    root: Path, tmp_path: Path
) -> None:
    path = form_26as(tmp_path)
    text = path.read_text(encoding="utf-8").replace("Sr,Name", "TAN of Deductor,Name")
    path.write_text(text, encoding="utf-8")
    assert load.load(fin_run(root), "acme", path)[0]["counterparty"] == "Customer One"

    path.write_text(text.replace("Sable Bank", ""), encoding="utf-8")
    with pytest.raises(DisclosureReadingInvalid, match="row!4: a row with no deductor"):
        load.load(fin_run(root), "acme", path)

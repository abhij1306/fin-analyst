"""SPEC-23 row 4: every playbook rule names the code that reads it, and that code reads it; the
company database holds each rule's value (`rule_values`), follows the playbook and is refused to
`fin sql --write`; a changed rule changes the views, the report and the gate inputs, naming its
source; revenue on invoice date has nothing to recast."""

import csv
import json
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import FigureTableWrite
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.adjustments import below_ebitda
from fin.diligence.gate_inputs import GATE_RULES, rule_rows
from fin.map.dictionary import TEMPLATES_DIR
from fin.paths import company_db_path
from fin.playbook.entries import NewEntry
from fin.playbook.rules import RULES
from fin.query.write import check_write_sql
from fin.reconcile.timing import INVOICE_DATE, Timing, recognised
from fin.report.data import report_rules
from fin.services import playbook as services
from tests.engagement_root import engagement_root

SRC = Path(__file__).resolve().parents[2] / "src" / "fin"
DAY = "2026-12-01"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_root(tmp_path_factory.mktemp("rules"))


@pytest.fixture
def con(tmp_path: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    path = tmp_path / "acme.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as found:
        yield found


def stored(root: Path, name: str) -> tuple[str, str | None, str]:
    with connect(company_db_path(root, "acme")) as con:
        row = con.execute(
            "SELECT value, entry, source FROM rule_values WHERE rule = ?", [name]
        ).fetchone()
    assert row is not None
    return row


def set_rule(con: duckdb.DuckDBPyConnection, name: str, value: str) -> None:
    con.execute("UPDATE rule_values SET value = ?, source = 'test' WHERE rule = ?", [value, name])


@pytest.mark.parametrize("name", sorted(RULES))
def test_every_rule_names_the_code_that_reads_it(name: str) -> None:
    readers = RULES[name].readers

    assert readers, f"{name} names no reader: wire it or remove it"
    for reader in readers:
        text = (SRC / reader).read_text(encoding="utf-8")
        if reader.endswith(".sql"):
            assert f"rule = '{name}'" in text, f"{reader} does not read {name}"
        else:
            assert f'"{name}"' in text or f"'{name}'" in text, f"{reader} does not name {name}"
            assert re.search(
                r"^from fin\.(playbook|reconcile\.timing|forensic\.books)", text, re.M
            ), reader


def test_a_new_database_holds_every_rule_at_its_default(con: duckdb.DuckDBPyConnection) -> None:
    found = dict(con.execute("SELECT rule, source FROM rule_values").fetchall())

    assert sorted(found) == sorted(RULES)
    assert set(found.values()) == {"fin's default"}


def test_the_stored_values_follow_the_playbook_and_name_the_entry(root: Path) -> None:
    new = NewEntry("top five", "show the top five customers", "customers", "acme",
                   "top_customers", "5", date=DAY)  # fmt: skip
    added = services.add_entry(root, new, via="cli", actor=USER)

    assert added.ok, added.lines
    assert added.lines[-1] == "rule values updated for acme"
    assert stored(root, "top_customers") == (
        "5",
        "P-001",
        f"playbook P-001, the user's words, {DAY}",
    )
    withdrawn = services.withdraw_entry(root, "P-001", "back to ten", via="cli", actor=USER)
    assert withdrawn.ok, withdrawn.lines
    assert stored(root, "top_customers") == ("10", None, "fin's default")


def test_a_proposed_entry_is_not_stored_until_the_user_confirms_it(
    root: Path, tmp_path: Path
) -> None:
    document = tmp_path / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    proposals = tmp_path / "p.json"
    item = {"decision": "Top five", "words": "the top five customers", "topic": "customers",
            "section": "section 1", "rule": "top_customers", "value": "5"}  # fmt: skip
    proposals.write_text(json.dumps([item]), encoding="utf-8")
    assert services.propose_entries(root, proposals, document, via="cli", actor=CLAUDE).ok
    ensure_database(company_db_path(root, "acme"), "company")

    assert stored(root, "top_customers") == ("10", None, "fin's default")
    assert services.decide_entries(root, ["P-001"], "confirmed", via="cli", actor=USER).ok
    assert stored(root, "top_customers")[:2] == ("5", "P-001")


def test_sql_write_refuses_the_rule_values(con: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(FigureTableWrite) as e:
        check_write_sql(con, "UPDATE rule_values SET value = '3' WHERE rule = 'top_customers'")

    assert "(found: rule_values)" in str(e.value)
    assert "`fin playbook add`" in str(e.value)


def test_nwc_accounts_and_ebitda_excludes_change_the_views(con: duckdb.DuckDBPyConnection) -> None:
    set_rule(
        con,
        "nwc_accounts",
        "trade_receivables:trade_receivables:1,trade_payables:trade_payables:-1",
    )
    set_rule(con, "ebitda_excludes", "finance_cost,depreciation,lease_rent")

    nwc = con.execute("SELECT account, component, nwc_sign FROM nwc_accounts ORDER BY 1").fetchall()
    ebitda = con.execute(
        "SELECT account FROM metric_input_accounts WHERE metric = 'ebitda' AND exceptional IS NULL "
        "ORDER BY 1"
    ).fetchall()

    assert nwc == [
        ("trade_payables", "trade_payables", -1),
        ("trade_receivables", "trade_receivables", 1),
    ]
    assert ebitda == [("depreciation",), ("finance_cost",), ("lease_rent",)]


def test_an_account_named_in_working_capital_brings_the_accounts_under_it(
    con: duckdb.DuckDBPyConnection,
) -> None:
    set_rule(
        con, "nwc_accounts", "inventories:inventories:1,stores_and_spares:other_current_assets:1"
    )
    con.execute(
        "INSERT INTO review_accounts VALUES ('stock_provision', 'finished_goods', -1), "
        "('spares_in_transit', 'stores_and_spares', 1)"
    )

    rows = con.execute(
        "SELECT * EXCLUDE (part_sign) FROM nwc_accounts WHERE account <> 'inventories'"
    ).fetchall()

    assert sorted(rows) == [
        ("finished_goods", "inventories", 1), ("loose_tools", "inventories", 1),
        ("other_inventories", "inventories", 1), ("raw_materials", "inventories", 1),
        ("spares_in_transit", "other_current_assets", 1),
        ("stock_in_trade", "inventories", 1), ("stock_provision", "inventories", -1),
        ("stores_and_spares", "other_current_assets", 1), ("work_in_progress", "inventories", 1),
    ]  # fmt: skip


def test_the_parts_of_an_account_are_those_of_the_dictionary(
    con: duckdb.DuckDBPyConnection,
) -> None:
    with (TEMPLATES_DIR / "schedule_iii.csv").open(encoding="utf-8") as f:
        tree = {
            (r["parent"], r["account"], int(r["sign"]))
            for r in csv.DictReader(f)
            if r["parent"] in ("inventories", "fixed_assets", "revenue")
        }

    assert set(con.execute("SELECT * FROM account_parts").fetchall()) == tree


def test_the_report_and_the_reclassification_check_name_the_rules(
    con: duckdb.DuckDBPyConnection,
) -> None:
    set_rule(con, "report_years", "3")
    set_rule(con, "ebitda_excludes", "finance_cost")

    counts, notes = report_rules(con)
    accounts, note = below_ebitda(con)

    assert counts == {"years": 3, "quarters": 5}
    assert "report_years = 3 (test)" in notes
    assert "day_count = 365 (fin's default)" in notes
    assert (accounts, note) == (("finance_cost",), "ebitda_excludes = finance_cost (test)")


@pytest.mark.parametrize("gate", sorted(GATE_RULES))
def test_a_changed_rule_changes_its_gate_inputs(con: duckdb.DuckDBPyConnection, gate: str) -> None:
    changed = {"G1": ("nwc_accounts", "trade_receivables:trade_receivables:1"),
               "G2": ("price_band", "0.05"), "G3": ("revenue_timing", INVOICE_DATE)}  # fmt: skip
    before = rule_rows(con, gate)

    set_rule(con, *changed[gate])

    assert rule_rows(con, gate) != before
    assert [r[0] for r in before] == sorted(GATE_RULES[gate])


def test_revenue_on_invoice_date_is_recognised_as_billed_with_nothing_to_recast() -> None:
    shares = recognised(INVOICE_DATE, Decimal("1200.00"), date(2024, 5, 20), date(2024, 6, 1),
                        date(2025, 5, 31))  # fmt: skip
    timing = Timing(INVOICE_DATE, "playbook P-004, the user's words, 2026-12-01")

    assert shares == {"2024-05": Decimal("1200.00")}
    assert timing.nothing == (
        "recognised on invoice date (playbook P-004, the user's words, 2026-12-01): nothing to "
        "recast"
    )
    assert Timing("service_days", "fin's default").nothing is None

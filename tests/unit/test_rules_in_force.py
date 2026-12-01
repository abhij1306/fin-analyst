"""The rules in force and the user's own records (audit fixes, 2026-12-01): a closed engagement's
rules stay in force until the next engagement opens; `rule_values` follows the playbook on the
first open of a company database (a hand edit, a new engagement, any reader); a closed engagement's
proposal neither waits nor can be confirmed; an entry confirmed by hand stays marked; a new account
cannot take a measure's name; a retired config key names the rule that replaced it."""

import json
import shutil
from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import DependencyVersionMismatch, InvalidMapping
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, utcnow
from fin.figures.measures import propose as propose_measure
from fin.map.dictionary import load_accounts
from fin.map.review_confirm import confirm
from fin.paths import company_db_path, config_path, playbook_path, review_dir
from fin.playbook import rule, values
from fin.playbook.entries import NewEntry
from fin.playbook.resolve import proposed_count
from fin.services import playbook as services
from tests.engagement_root import engagement_root, with_proposal

DAY = "2026-11-30"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_root(tmp_path_factory.mktemp("rules-in-force"))


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def add(root: Path, scope: str = "acme", value: str = "annual_slices") -> None:
    new = NewEntry("Recognise revenue by contract year", "use yearly slices", "revenue", scope,
                   "revenue_timing", value, DAY)  # fmt: skip
    result = services.add_entry(root, new, via="cli", actor=USER)
    assert result.ok, result.lines


def held(root: Path) -> str:
    """What a reader that only connects (`fin sql`) finds in rule_values."""
    with connect(company_db_path(root, "acme")) as con:
        return str(values.read(con, "revenue_timing").value)


def sql(root: Path, statement: str) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(statement, [utcnow()] if "?" in statement else [])


def test_closing_an_engagement_keeps_its_rules_until_the_next_one_opens(root: Path) -> None:
    add(root)
    sql(root, "UPDATE engagement SET status = 'closed', closed_at = ?")

    closed = rule(root, "acme", "revenue_timing")
    closed_view = held(root)
    sql(
        root,
        "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
        "VALUES ('FY26', 100000, 'open', 'r1', ?)",
    )

    assert (closed.value, closed.entry) == ("annual_slices", "P-001")
    assert closed_view == "annual_slices"
    assert rule(root, "acme", "revenue_timing").source == "fin's default"
    assert held(root) == "service_days"
    assert services.show(root, "acme")["engagement_id"] == 2


def test_a_hand_edit_reaches_every_reader_and_stays_marked(root: Path) -> None:
    add(root, "all")
    path = playbook_path(root)
    path.write_text(
        path.read_text(encoding="utf-8").replace("annual_slices", "invoice_date"),
        encoding="utf-8",
    )

    seen = held(root)
    marked = services.show(root, "acme")["confirmed_outside_fin"]
    add(root, "acme", "service_days")
    later = services.show(root, "acme")

    assert seen == "invoice_date"
    assert marked == ["P-001"]
    assert later["confirmed_outside_fin"] == ["P-001"]
    assert later["edited_outside_fin"] is False
    assert any("P-001; withdraw it" in line for line in services.format_show(later))


def test_an_unreadable_playbook_leaves_the_values_and_opens_the_database(root: Path) -> None:
    add(root)
    playbook_path(root).write_text("[[entry]\n", encoding="utf-8")

    assert held(root) == "annual_slices"


def test_a_closed_engagements_proposal_neither_waits_nor_is_confirmed(
    root: Path, tmp_path: Path
) -> None:
    document = tmp_path / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    proposals = tmp_path / "p.json"
    item = {"decision": "Slice by year", "words": "yearly", "topic": "revenue",
            "section": "section 1", "scope": "acme", "rule": "revenue_timing",
            "value": "annual_slices"}  # fmt: skip
    proposals.write_text(json.dumps([item]), encoding="utf-8")
    assert services.propose_entries(root, proposals, document, via="cli", actor=CLAUDE).ok
    waiting_open = proposed_count(root, "acme")
    sql(root, "UPDATE engagement SET status = 'closed', closed_at = ?")

    result = services.decide_entries(root, ["P-001"], "confirmed", via="ui", actor=USER)
    rejected = services.decide_entries(root, ["P-001"], "rejected", via="ui", actor=USER)

    assert waiting_open == 1
    assert proposed_count(root, "acme") == 0
    assert (result.ok, result.code) == (False, "E711")
    assert "engagement #1 of acme, which is not open" in result.lines[-1]
    assert rejected.ok


def test_a_new_account_cannot_take_the_name_of_a_measure(tmp_path: Path) -> None:
    root = with_proposal(tmp_path)
    propose_measure(Run("measure propose", {}, root), "tonnes_sold", unit_of_measure="MT",
                    label="Tonnes sold", description="Tonnes dispatched", actor=CLAUDE)  # fmt: skip
    pending = review_dir(root, "acme") / "pending.json"
    data = json.loads(pending.read_text(encoding="utf-8"))
    data["items"][0] |= {"account": "tonnes_sold", "new_account": {
        "parent": None, "sign": None, "unit": "rupees", "description": "Tonnes"}}  # fmt: skip
    pending.write_text(json.dumps(data), encoding="utf-8")
    run = Run("review confirm", {}, root)

    with pytest.raises(InvalidMapping, match="'tonnes_sold' is already a measure"):
        confirm(run, "acme", [1], actor=USER)
    assert "tonnes_sold" not in load_accounts(root)


def test_a_retired_fdd_key_names_the_rule_that_replaced_it(root: Path) -> None:
    path = config_path(root)
    path.write_text(
        path.read_text(encoding="utf-8").replace("[fdd]\n", "[fdd]\ncoverage_top_n = 15\n", 1),
        encoding="utf-8",
    )

    with pytest.raises(DependencyVersionMismatch, match="fin playbook add --rule top_customers"):
        load_config(root)

"""The report's sections (SPEC-23 row 6): a saved metric's new category is a section with the title
proposed with it; the narrative's own sections come after the fixed ones and are linted; the summary
and quarter rows are rules checked against metric_definitions (E710)."""

from pathlib import Path

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import (
    NarrativeHasTypedNumbers,
    PlaybookEntryInvalid,
    SavedMetricInvalid,
)
from fin.audit.logger import Run
from fin.config import DEFAULT_CONFIG_TOML, load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.metrics.saved import decide, propose
from fin.paths import audit_db_path, company_db_path
from fin.playbook.entries import NewEntry
from fin.playbook.rules import parse_value
from fin.report.document import build, narrative_facts, stub
from fin.report.lint import lint
from fin.report.make import collect
from fin.report.sections import (
    category_rows,
    key_rows,
    quarter_rows,
)
from fin.services import playbook
from tests.unit.question_fixtures import copy_root, make_template

pytestmark = pytest.mark.timeout(240)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_template(tmp_path_factory)


@pytest.fixture
def root(data_root: Path, template: Path) -> Path:
    copied = copy_root(template, data_root)
    (copied / "config.toml").write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    return copied


def saved(root: Path, name: str, category: str, title: str | None = None) -> None:
    propose(Run("metric", {}, root), name, "cfo / revenue", unit="ratio", label=name.title(),
            category=category, definition="Cash from operations over revenue.", company="acme",
            category_title=title, actor=CLAUDE)  # fmt: skip
    decide(Run("metric", {}, root), name, "confirmed", "acme", actor=USER)


def document(root: Path, narrative: str) -> str:
    display = load_config(root).display_for("acme")
    return build("acme", "standalone", display, narrative, collect(root, "acme", "standalone"))[0]


def test_a_new_category_is_a_section_with_the_title_proposed_with_it(root: Path) -> None:
    saved(root, "plant_cash", "plant_measures", "Plant measures")
    saved(root, "line_cash", "line_output")
    saved(root, "own_ttm", "ttm")
    collected = collect(root, "acme", "standalone")
    data = collected["statements"]

    titles = data["section_titles"]
    assert list(titles)[-3:] == ["plant_measures", "line_output", "company_measures"]
    assert titles["plant_measures"] == "Plant measures"
    assert titles["line_output"] == "Line output"
    assert category_rows(data, "plant_measures") == [("metric", "plant_cash")]
    assert category_rows(data, "company_measures") == [("metric", "own_ttm")]
    display = load_config(root).display
    assert "## Plant measures\n" in stub("acme", "standalone", display, collected)
    facts = narrative_facts(collected, display)
    assert facts[facts.index("Plant measures") + 1].startswith("  metric:plant_cash ")


@pytest.mark.parametrize(
    ("category", "title", "problem"),
    [
        ("findings", None, "fixed section"),
        ("cash_flow", "Cash", "has its own title"),
        ("plant", "Summary", "title of a report section"),
        ("plant", "Plant 2", "no digits"),
        ("plant", "Plant <b>", "letters, spaces"),
        ("line2", None, "no digits"),
    ],
)
def test_a_category_and_its_title_are_checked(
    root: Path, category: str, title: str | None, problem: str
) -> None:
    with pytest.raises(SavedMetricInvalid, match=problem):
        saved(root, "refused", category, title)


def test_the_narratives_own_section_renders_after_the_fixed_ones(root: Path) -> None:
    data = collect(root, "acme", "standalone")
    narrative = stub("acme", "standalone", load_config(root).display, data)
    narrative += "\n## Our notes\n\nRevenue {{fact:revenue:FY25}}.\n"
    text = document(root, narrative)

    notes = text.index("## Our notes")
    assert text.index("## Data coverage") < notes < text.index("## Appendix: standard statements")
    assert "{{fact:" not in text[notes:]
    with pytest.raises(NarrativeHasTypedNumbers):
        lint(narrative + "About five plants, of which 3 run.\n", "narrative.md")


def test_the_summary_and_quarter_rows_are_rules_checked_when_used(root: Path) -> None:
    ensure_database(audit_db_path(root), "audit")
    new = NewEntry("Summary rows", "show roe and cfo", "reporting", "all", "report_key_metrics",
                   "roe,fact:cfo", "2026-12-01")  # fmt: skip
    assert playbook.add_entry(root, new, via="cli", actor=USER).ok

    data = collect(root, "acme", "standalone")["statements"]
    assert data["key_rows"] == [("metric", "roe"), ("fact", "cfo")]
    assert any(note.startswith("report_key_metrics = roe,fact:cfo") for note in data["rules"])

    for rule, value in (
        ("report_key_metrics", "roe,no_such_metric"),
        ("report_key_metrics", "fact:no_such_account"),
        ("report_quarter_metrics", "fact:revenue"),
    ):
        db = company_db_path(root, "acme")
        with connect(db, write=True, rules=False) as con:
            con.execute("UPDATE rule_values SET value = ? WHERE rule = ?", [value, rule])
        with connect(db, rules=False) as con, pytest.raises(PlaybookEntryInvalid) as error:
            key_rows(con, {"revenue", "cfo"}) if rule == "report_key_metrics" else quarter_rows(con)
        assert error.value.code == "E710" and rule in error.value.message


def test_the_report_rules_parse_names() -> None:
    assert parse_value("report_key_metrics", "fact:revenue, roe") == ("fact:revenue", "roe")
    for rule, text in (("report_key_metrics", "Bad Name"), ("report_quarter_metrics", "fact:pat")):
        with pytest.raises(PlaybookEntryInvalid):
            parse_value(rule, text)

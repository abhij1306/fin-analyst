"""Reports built from the data folder (SPEC-23 row 6): a saved metric's new category is a section
with the title proposed with it; the narrative's own sections render after the fixed ones and are
linted; a data-folder template is used, recorded by its sha256, and E605 when it does not render;
the summary and quarter rows are rules checked against metric_definitions (E710)."""

import hashlib
from pathlib import Path
from typing import Any

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import (
    NarrativeHasTypedNumbers,
    PlaybookEntryInvalid,
    ReportRenderFailed,
    ReportTemplateFailed,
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
from fin.report import render
from fin.report.data import collect
from fin.report.lint import lint
from fin.report.render import build, make_report, report_dir, sections, stub
from fin.report.sections import (
    category_rows,
    key_rows,
    load_template,
    quarter_rows,
    shipped_template,
)
from fin.services import playbook
from tests.unit.question_fixtures import copy_root, make_template

pytestmark = pytest.mark.timeout(240)

OWN_TEMPLATE = """---
title: "{{title}}"
format:
  html: default
---

Our own layout.

{{narrative:summary}}

{{section:extra}}
"""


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


def built(root: Path, narrative: str, **given: Any) -> render.Built:
    data = collect(root, "acme", "standalone")
    display = load_config(root).display_for("acme")
    return build("acme", "standalone", display, narrative, data, **given)


def own_template(root: Path, text: str = OWN_TEMPLATE) -> Path:
    path = root / "templates" / "report" / "health.qmd"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_new_category_is_a_section_with_the_title_proposed_with_it(root: Path) -> None:
    saved(root, "plant_cash", "plant_measures", "Plant measures")
    saved(root, "line_cash", "line_output")
    saved(root, "own_ttm", "ttm")
    data = collect(root, "acme", "standalone")

    titles = data["section_titles"]
    assert list(titles)[-3:] == ["plant_measures", "line_output", "company_measures"]
    assert titles["plant_measures"] == "Plant measures"
    assert titles["line_output"] == "Line output"
    assert category_rows(data, "plant_measures") == [("metric", "plant_cash")]
    assert category_rows(data, "company_measures") == [("metric", "own_ttm")]
    assert {"plant_measures", "line_output"} <= set(sections(data))
    text = stub("acme", "standalone", data)
    assert "## Plant measures\n<!-- What this section's table shows:" in text
    assert "- Plant_Cash (plant_cash): Cash from operations over revenue." in text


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
    narrative = (
        stub("acme", "standalone", data) + "\n## Our notes\n\nRevenue {{fact:revenue:FY25}}.\n"
    )
    qmd = built(root, narrative).qmd

    notes = qmd.index("## Our notes")
    assert qmd.index("## Data coverage") < notes < qmd.index("## Appendix: standard statements")
    assert "{{fact:" not in qmd[notes:]
    with pytest.raises(NarrativeHasTypedNumbers):
        lint(narrative + "About five plants, of which 3 run.\n", "narrative.md")


def test_a_data_folder_template_is_used_and_recorded_by_its_sha256(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = own_template(root)
    sha = hashlib.sha256(OWN_TEMPLATE.encode("utf-8")).hexdigest()
    found = load_template(root, "health")
    assert (found.own, found.record()) == (True, f"sha256:{sha}")
    folder = report_dir(root, "acme", "standalone")
    folder.mkdir(parents=True)
    (folder / "narrative.md").write_text("## Summary\n\nAs filed.\n\n## Our notes\n\nText.\n")
    rendered: list[str] = []
    monkeypatch.setattr(render, "_render_files", lambda _f, _t, b, *_: rendered.append(b.qmd) or [])
    run = Run("report", {}, root)

    result = make_report(run, "acme", None, False)

    assert "Our own layout." in rendered[0] and "## Our notes" in rendered[0]
    assert result["template"] == {"report": "health", "path": str(path), "from": "data folder",
                                  "sha256": sha}  # fmt: skip
    rows = [row for table, row in run._records if table == "reports"]
    assert rows[0]["template_commit"] == f"sha256:{sha}"


def test_a_data_folder_template_that_does_not_render_is_e605(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_template(root)
    narrative = "## Summary\n\nAs filed.\n"
    folder = report_dir(root, "acme", "standalone")
    folder.mkdir(parents=True)
    (folder / "narrative.md").write_text(narrative)

    def fails(*_: Any) -> list[str]:
        raise ReportRenderFailed("quarto render exited with 1")

    monkeypatch.setattr(render, "_render_files", fails)
    with pytest.raises(ReportTemplateFailed) as error:
        make_report(Run("report", {}, root), "acme", None, False)
    assert error.value.code == "E605" and "not used in its place" in error.value.message

    unknown = own_template(root, OWN_TEMPLATE + "{{table:nothing}}\n")
    with pytest.raises(ReportTemplateFailed, match="unknown placeholder"):
        built(root, narrative, template=load_template(root, "health"))
    unknown.write_text(OWN_TEMPLATE.replace("{{section:extra}}", ""), encoding="utf-8")
    with pytest.raises(ReportTemplateFailed, match="has no"):
        built(root, narrative + "## Our notes\n\nText.\n", template=load_template(root, "health"))


@pytest.mark.parametrize("name", ["health", "diligence", "fdd"])
def test_a_copy_of_the_shipped_template_is_accepted(tmp_path: Path, name: str) -> None:
    shipped = shipped_template(name).text
    path = tmp_path / "templates" / "report" / f"{name}.qmd"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(shipped, encoding="utf-8")

    assert load_template(tmp_path, name).own


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("Revenue grew 12% in the year.\n", "types a number"),
        ("```{python}\nprint(1)\n```\n", "runs code"),
        ("Inline `{python} 40 + 2`.\n", "runs code"),
        ("{{< include other.md >}}\n", "runs code"),
    ],
)
def test_a_data_folder_template_that_types_a_number_or_runs_code_is_e605(
    tmp_path: Path, body: str, problem: str
) -> None:
    own_template(tmp_path, OWN_TEMPLATE + body)

    with pytest.raises(ReportTemplateFailed, match=problem):
        load_template(tmp_path, "health")


def test_a_front_matter_filter_is_e605(tmp_path: Path) -> None:
    own_template(tmp_path, OWN_TEMPLATE.replace("format:", "filters:\n  - own.lua\nformat:"))

    with pytest.raises(ReportTemplateFailed, match="runs code"):
        load_template(tmp_path, "health")


def test_the_summary_and_quarter_rows_are_rules_checked_when_used(root: Path) -> None:
    ensure_database(audit_db_path(root), "audit")
    new = NewEntry("Summary rows", "show roe and cfo", "reporting", "all", "report_key_metrics",
                   "roe,fact:cfo", "2026-12-01")  # fmt: skip
    assert playbook.add_entry(root, new, via="cli", actor=USER).ok

    data = collect(root, "acme", "standalone")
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

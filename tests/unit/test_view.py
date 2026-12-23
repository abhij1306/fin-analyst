"""The deal page's files and presses (`fin.view`, docs/ui.md): sync writes only what changed and
names the company in the page; a link must be claude.ai's; a press fin cannot take is refused before
anything runs."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.audit.errors import ActionInvalid, DependencyMissing
from fin.cli import app
from fin.view import actions, sync
from fin.view.tabs import TABS, checklist_lines, line

runner = CliRunner()


@pytest.fixture
def kestrel(clean_root: Callable[..., Path]) -> Path:
    return clean_root("kestrel")


def test_sync_writes_every_file_then_only_what_changed(kestrel: Path) -> None:
    first = sync.sync(kestrel, "kestrel")
    folder = Path(first["dir"])

    assert sorted(first["changed"]) == sorted(
        ["index.html", "deal.json", *(f"{name}.json" for name in TABS)]
    )
    assert "<title>kestrel deal</title>" in (folder / "index.html").read_text(encoding="utf-8")
    deal = json.loads((folder / "deal.json").read_text(encoding="utf-8"))
    assert [name for name, _ in deal["tabs"]] == list(TABS)
    assert first["url"] is None

    (folder / "queries.json").write_text("{}", encoding="utf-8")
    assert sync.sync(kestrel, "kestrel")["changed"] == ["queries.json"]
    assert sync.sync(kestrel, "kestrel")["changed"] == []


def test_the_page_loads_nothing_from_another_address() -> None:
    page = sync.PAGE.read_text(encoding="utf-8")
    assert "http://" not in page
    assert "https://" not in page
    assert "//fonts" not in page


def test_the_link_is_recorded_and_must_be_a_claude_artifact(kestrel: Path) -> None:
    with pytest.raises(DependencyMissing):
        sync.set_link(kestrel, "kestrel", "https://example.com/page")
    assert sync.link(kestrel, "kestrel") is None

    result = runner.invoke(app, ["view", "link", "kestrel", "https://claude.ai/artifact/abc"])

    assert result.exit_code == 0, result.output
    assert sync.link(kestrel, "kestrel") == "https://claude.ai/artifact/abc"


@pytest.mark.parametrize(
    "press",
    [
        "nothing-real:1",
        "mapping-confirm:",
        "mapping-confirm:1;2",
        "gate-approve:G9",
        "adjust-reject:3",
        "query-withdraw:4:",
        "query-close:4:why",
    ],
)
def test_a_press_fin_cannot_take_is_e008(press: str) -> None:
    with pytest.raises(ActionInvalid):
        actions.parse(press)


def test_apply_runs_nothing_when_one_press_is_invalid(kestrel: Path) -> None:
    result = runner.invoke(app, ["view", "apply", "kestrel", "finding-accept:1", "nothing-real:2"])

    assert result.exit_code != 0
    assert "E008" in result.output + result.stderr
    assert "finding-accept" not in result.stdout


def test_a_press_parses_to_its_target_and_reason() -> None:
    _, ids, given = actions.parse("adjust-reject:3,5:not supported by the ledger")
    assert (ids, given) == ([3, 5], {"target": "rejected", "reason": "not supported by the ledger"})
    assert actions.parse("gate-approve:g2")[1] == "G2"


def test_a_checklist_says_each_open_item_once_with_its_periods() -> None:
    cutoff = "cutoff has not run (`fin reconcile acme cutoff --period {}`)"
    checklist = [
        {"ok": True, "text": "no held documents"},
        {"ok": False, "text": "FY23: " + cutoff.format("FY23")},
        {"ok": False, "text": "FY24: " + cutoff.format("FY24")},
        {"ok": False, "text": "FY24: the recast has not run (`fin recast run acme --period FY24`)"},
    ]
    command = "fin reconcile acme cutoff --period <period>"
    assert checklist_lines(checklist) == [
        line("cutoff has not run", "open", "FY23, FY24", (command,)),
        line("the recast has not run", "open", "FY24", ("fin recast run acme --period FY24",)),
        line("no held documents", "ok"),
    ]

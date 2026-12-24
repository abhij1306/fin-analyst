"""The deal page's files and presses (`fin.view`, docs/ui.md): sync writes the page and its data,
with the time; a link must be claude.ai's; a press fin cannot take is refused before anything
runs."""

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.audit.errors import ActionInvalid, DependencyMissing
from fin.audit.logger import Run
from fin.cli import app
from fin.view import actions, sync, tabs
from fin.view.tabs import TABS, checklist_lines, line

runner = CliRunner()
HASH = "0" * 12


@pytest.fixture
def kestrel(clean_root: Callable[..., Path]) -> Path:
    return clean_root("kestrel")


def test_sync_writes_the_page_and_its_data_with_the_time(kestrel: Path) -> None:
    made = sync.sync(kestrel, "kestrel")
    folder = Path(made["dir"])

    assert sorted(p.name for p in folder.iterdir()) == ["deal.json", "index.html"]
    assert made["files"] == ["index.html", "deal.json"]
    assert "<title>kestrel deal</title>" in (folder / "index.html").read_text(encoding="utf-8")
    deal = json.loads((folder / "deal.json").read_text(encoding="utf-8"))
    assert [tab["name"] for tab in deal["tabs"]] == list(TABS)
    assert deal["as_of"] == made["as_of"]
    assert made["url"] is None


def test_a_finding_on_a_figure_per_share_is_in_rupees_and_names_its_scope(
    kestrel: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = {
        "company": "kestrel", "doc_id": 1, "file_id": None,
        "finding_id": 1, "status": "open", "period": "FY25", "label": "eps_basic",
        "finding": "differ", "check_name": "verify_reading", "statement": "profit_and_loss",
        "message": "FY25 consolidated: eps_basic differs", "file_name": "a.pdf",
        "fin_printed": None, "other_printed": None, "fin_value": Decimal("12.50"),
        "other_value": Decimal("12.75"), "difference": Decimal("0.25"), "fin_source": "p. 3",
        "other_file": None, "other_source": None,
    }  # fmt: skip
    monkeypatch.setattr(tabs, "list_findings", lambda *_: [found])

    [shown] = tabs._findings(Run("view", {}, kestrel), "kestrel")["rows"]

    assert shown["cells"][5:8] == ["12.50", "12.75", "0.25"]
    assert "consolidated" in str(shown["detail"])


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
        f"nothing-real:1@{HASH}",
        f"mapping-confirm:@{HASH}",
        f"mapping-confirm:1;2@{HASH}",
        f"gate-approve:G9@{HASH}",
        f"adjust-reject:3@{HASH}",
        f"query-withdraw:4@{HASH}:",
        f"query-close:4@{HASH}:why",
    ],
)
def test_a_press_fin_cannot_take_is_e008(press: str) -> None:
    with pytest.raises(ActionInvalid):
        actions.parse(press)


def test_apply_runs_nothing_when_one_press_is_invalid(kestrel: Path) -> None:
    result = runner.invoke(
        app, ["view", "apply", "kestrel", f"finding-accept:1@{HASH}", f"nothing-real:2@{HASH}"]
    )

    assert result.exit_code != 0
    assert "E008" in result.output + result.stderr
    assert "finding-accept" not in result.stdout


def test_a_press_parses_to_its_target_and_reason() -> None:
    _, ids, given, _ = actions.parse(f"adjust-reject:3,5@{HASH}:not supported by the ledger")
    assert (ids, given) == ([3, 5], {"target": "rejected", "reason": "not supported by the ledger"})
    assert actions.parse(f"gate-approve:g2@{HASH}")[1] == "G2"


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

"""`fin fdd finding` and `fin report` end to end through the CLI (docs/product.md F8): Claude
proposes findings with an amount only from linked evidence, only the user's final reaches the
report, `fin sql --write` cannot change them, and the report says which are final."""

import json
from pathlib import Path
from typing import Any

import pytest

from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.paths import company_db_path
from tests.helpers import fin

PROPOSE = [
    "fdd", "finding", "propose", "acme", "--area", "qoe", "--title", "Legal fees added back",
    "--observation", "Legal fees for a settled dispute are in other expenses.",
    "--severity", "high", "--impact", "ebitda", "--deal", "spa_protection",
    "--evidence", "Notes to accounts p. 12", "--adjustment", "1",
]  # fmt: skip


@pytest.fixture
def root(init_root: Path) -> Path:
    ensure_database(company_db_path(init_root, "acme"), "company")
    opened = fin("engagement", "open", "acme", "--periods", "FY24,FY25")
    assert opened.exit_code == 0, opened.output
    with connect(company_db_path(init_root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
            "revenue_effect, cost_effect, description, source_ref, status, created_run_id, "
            "created_at, status_run_id, status_at) VALUES (1, 'FY25', 'standalone', "
            "'normalisation', 'both', 250000, 0, -250000, 'One-off legal fees', 'Notes p. 12', "
            "'proposed', 'r', now(), 'r', now())"
        )
    return init_root


def test_findings_through_the_cli(root: Path, audit_query: Any) -> None:
    proposed = fin(*PROPOSE)
    typed = fin(*PROPOSE[:-2], "--observation", "Fees of 25 lakh.")
    listed = fin("fdd", "finding", "list", "acme", "--json")
    final = fin("fdd", "finding", "final", "acme", "1")
    again = fin("fdd", "finding", "drop", "acme", "1")
    write = fin("sql", "acme", "--write", "--sql", "UPDATE fdd_findings SET severity = 'low'")

    assert proposed.exit_code == 0, proposed.output
    assert "[draft] high qoe: Legal fees added back" in proposed.output
    assert "from adjustment #1 (proposed)" in proposed.output
    assert typed.exit_code == 2
    assert "E970" in typed.output
    rows = json.loads(listed.stdout)
    assert [(r["finding_id"], r["status"]) for r in rows] == [(1, "draft")]
    assert final.exit_code == 0
    assert "[final]" in final.output
    assert again.exit_code == 2
    assert "E971" in again.output
    assert write.exit_code != 0
    assert "E806" in write.output
    events = audit_query("SELECT message FROM events WHERE stage = 'fdd' ORDER BY recorded_at, seq")
    assert [e[0] for e in events] == [
        "FDD finding #1: proposed (high, qoe)",
        "FDD finding #1: draft -> final",
    ]


def test_the_report_has_the_final_findings_and_marks_a_draft_only_when_asked(root: Path) -> None:
    fin(*PROPOSE)
    first = fin("report", "acme")

    assert first.exit_code == 0, first.output
    folder = Path(json.loads(first.stdout)["narrative_path"]).parent
    assert "Legal fees added back" not in (folder / "report.md").read_text(encoding="utf-8")
    assert fin("report", "acme", "--drafts").exit_code == 0
    assert "finding #1) [draft]" in (folder / "report.md").read_text(encoding="utf-8")


def test_a_final_finding_and_the_gates_need_no_report(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("fin.report.make.make", lambda *_: pytest.fail("a report was made"))
    fin(*PROPOSE)
    assert fin("fdd", "finding", "final", "acme", "1").exit_code == 0
    assert fin("gate", "status", "acme").exit_code == 0
    assert not (root / "reports").exists() or not list((root / "reports").rglob("*.md"))

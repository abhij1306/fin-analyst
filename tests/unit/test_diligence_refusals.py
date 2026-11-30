"""Refusals of the diligence commands, each run as the user runs it (gaps.md findings 1, 2, 4, 5,
8, 9, 10) and the engagement's stub accepted where a command takes --period."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.cli import app
from fin.db.conn import connect
from fin.paths import company_db_path
from tests.engagement_root import engagement_root

runner = CliRunner()
QUERY = ["--amount", "150000", "--scope", "standalone", "--source", "TB FY25!B4"]


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = engagement_root(tmp_path)
    monkeypatch.setenv("FIN_DATA_DIR", str(data))
    return data


def fin(*args: str) -> object:
    return runner.invoke(app, list(args))


def rows(root: Path, sql: str) -> list[tuple[object, ...]]:
    with connect(company_db_path(root, "acme")) as con:
        return con.execute(sql).fetchall()


def raise_query(period: str = "FY25", question: str = "Why?") -> None:
    result = fin("query", "raise", "acme", *QUERY, "--period", period, "--question", question)
    assert result.exit_code == 0, result.output


def to_status(*steps: str) -> None:
    for step in steps:
        result = fin("query", step, "acme", "1")
        assert result.exit_code == 0, result.output


def add_stub(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "UPDATE engagement SET stub = 'FY26-YTD-SEP', stub_start = DATE '2025-04-01', "
            "stub_end = DATE '2025-09-30'"
        )


def test_a_query_can_name_the_engagements_stub(root: Path) -> None:
    add_stub(root)

    raise_query("FY26-YTD-SEP")

    assert rows(root, "SELECT period, status FROM accountant_queries") == [
        ("FY26-YTD-SEP", "draft")
    ]


def test_a_period_that_is_neither_a_period_nor_a_stub_is_refused(root: Path) -> None:
    result = fin("query", "raise", "acme", *QUERY, "--period", "FY26-YTD", "--question", "Why?")

    assert result.exit_code == 2
    assert "FY26-YTD-SEP" in result.output
    assert rows(root, "SELECT count(*) FROM accountant_queries") == [(0,)]


def test_the_forensic_tests_run_for_the_stub_alone(root: Path) -> None:
    add_stub(root)

    result = fin("forensic", "run", "acme", "--period", "FY26-YTD-SEP")

    assert result.exit_code == 0, result.output
    assert {p for (p,) in rows(root, "SELECT DISTINCT period FROM forensic_runs")} == {
        "FY26-YTD-SEP"
    }


def test_answering_a_draft_query_is_refused_and_archives_no_reply(
    root: Path, tmp_path: Path
) -> None:
    raise_query()
    reply = tmp_path / "reply.txt"
    reply.write_text("The difference is a timing item.", encoding="utf-8")

    result = fin("query", "answer", "acme", "1", "--file", str(reply))

    assert result.exit_code == 2
    assert "E805" in result.output
    assert rows(root, "SELECT status, answer FROM accountant_queries") == [("draft", None)]
    archive = root / "archive" / "acme"
    assert not archive.exists() or list(archive.iterdir()) == []


def test_a_sent_query_cannot_skip_answered_on_the_way_to_closed(root: Path) -> None:
    raise_query()
    to_status("approve", "sent")

    result = fin("query", "close", "acme", "1")

    assert result.exit_code == 2
    assert "E805" in result.output
    assert rows(root, "SELECT status FROM accountant_queries") == [("sent",)]


def test_closing_two_queries_when_one_is_not_answered_changes_neither(root: Path) -> None:
    raise_query()
    raise_query(question="And this one?")
    for step in ("approve", "sent"):
        assert fin("query", step, "acme", "1", "2").exit_code == 0
    assert fin("query", "answer", "acme", "1", "--text", "A timing item.").exit_code == 0

    result = fin("query", "close", "acme", "1", "2")

    assert result.exit_code == 2
    assert "E805" in result.output
    assert rows(root, "SELECT query_id, status FROM accountant_queries ORDER BY 1") == [
        (1, "answered"),
        (2, "sent"),
    ]


def propose_finding() -> None:
    proposed = fin(
        "fdd", "finding", "propose", "acme", "--area", "other", "--title", "A difference",
        "--observation", "The books differ.", "--severity", "low", "--impact", "none",
        "--deal", "none", "--evidence", "the books",
    )  # fmt: skip
    assert proposed.exit_code == 0, proposed.output


def test_an_fdd_finding_update_with_no_field_is_refused_and_changes_nothing(root: Path) -> None:
    propose_finding()
    before = rows(root, "SELECT * FROM fdd_findings")

    result = fin("fdd", "finding", "update", "acme", "1")

    assert result.exit_code == 2
    assert "E008" in result.output
    assert rows(root, "SELECT * FROM fdd_findings") == before


@pytest.mark.parametrize("flag", ["--diligence", "--fdd"])
def test_a_diligence_report_without_an_engagement_is_refused(root: Path, flag: str) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("DELETE FROM engagement")

    result = fin("report", "acme", flag)

    assert result.exit_code == 2
    assert "E873" in result.output
    reports = root / "reports" / "acme"
    assert not reports.exists() or list(reports.iterdir()) == []


@pytest.mark.parametrize("option", [["--test", "nope"], ["--period", "FY99"]])
def test_an_unknown_forensic_test_or_period_runs_nothing(root: Path, option: list[str]) -> None:
    result = fin("forensic", "run", "acme", *option)

    assert result.exit_code == 2
    assert "E991" in result.output
    assert rows(root, "SELECT count(*) FROM forensic_runs") == [(0,)]


def test_an_eval_bundle_with_no_company_database_writes_nothing(root: Path) -> None:
    company_db_path(root, "acme").unlink()

    result = fin("eval", "bundle")

    assert result.exit_code == 2
    assert "E832" in result.output
    evals = root / "evals"
    assert not evals.exists() or not list(evals.glob("bundle-*"))


def test_the_open_item_for_a_draft_finding_names_a_command_that_exists(root: Path) -> None:
    propose_finding()

    result = fin("engagement", "status", "acme")

    [line] = [x for x in result.output.splitlines() if "draft FDD findings" in x]
    assert "`fin fdd finding list acme`" in line
    assert "--status" not in line
    assert fin("fdd", "finding", "list", "acme").exit_code == 0

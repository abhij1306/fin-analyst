"""FDD F2 (docs/product.md): management inquiries as queries with a topic, the checklist, the
playbook rule inquiry_topics and the query export of an inquiry, on an empty engagement."""

import shutil
from pathlib import Path

import pytest
import typer

from fin.actor import USER
from fin.audit.errors import FinError
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import export_data, export_docs, inquiries, queries
from fin.diligence.cli_checks import check_raise_options
from fin.diligence.engagement import open_engagement_row
from fin.paths import audit_db_path, company_db_path
from fin.playbook.entries import NewEntry
from fin.playbook.rules_diligence import INQUIRY_TOPICS
from fin.services import playbook
from fin.services.result import ActionResult
from tests.fdd_bsheet_fixtures import seed
from tests.helpers import run
from tests.template_fixtures import confirmed_file


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data = tmp_path_factory.mktemp("f2") / "data"
    data.mkdir()
    write_default_config(data)
    ensure_database(audit_db_path(data), "audit")
    ensure_database(company_db_path(data, "acme"), "company")
    with connect(company_db_path(data, "acme"), write=True) as con:
        seed(con)
    return data


@pytest.fixture
def root(template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = Path(shutil.copytree(template, tmp_path / "data"))
    monkeypatch.setenv("FIN_DATA_DIR", str(data))
    return data


def raise_one(root: Path, topic: str = "tax", **kw: str | None) -> dict:
    return inquiries.raise_inquiry(
        run(root),
        "acme",
        topic=topic,
        question="Are there open tax notices?",
        period=kw.get("period"),
        scope=kw.get("scope"),
    )


def test_inquiry_is_a_draft_query_with_a_topic_and_no_amount(root: Path) -> None:
    row = raise_one(root, period="FY24")
    assert (row["status"], row["topic"], row["amount"], row["period"]) == (
        "draft",
        "tax",
        None,
        "FY24",
    )
    assert row["sources"] == inquiries.INQUIRY_SOURCE
    [listed] = queries.list_queries(run(root), "acme")
    assert listed["topic"] == "tax"
    assert "inquiry: tax" in queries.format_query(listed)


def test_inquiry_follows_the_query_life_cycle(root: Path) -> None:
    row = raise_one(root)
    queries.set_status(run(root), "acme", [row["query_id"]], "approved")
    queries.set_status(run(root), "acme", [row["query_id"]], "sent")
    [done] = queries.set_status(
        run(root), "acme", [row["query_id"]], "answered", answer="None open", answer_source="r.pdf"
    )
    assert (done["status"], done["answer"], done["topic"]) == ("answered", "None open", "tax")


def test_unknown_topic_and_period_are_refused(root: Path) -> None:
    with pytest.raises(FinError) as caught:
        raise_one(root, topic="weather")
    assert caught.value.code == "E910"
    with pytest.raises(FinError) as caught:
        raise_one(root, period="FY19")
    assert caught.value.code == "E881"
    assert queries.list_queries(run(root), "acme") == []


def test_token_the_company_does_not_have_is_refused(root: Path) -> None:
    fin_run = run(root)
    with pytest.raises(FinError) as caught:
        inquiries.raise_inquiry(
            fin_run, "acme", topic="tax", question="Why CUST-9999?", period=None, scope=None
        )
    assert caught.value.code == "E861"


def test_checklist_shows_topics_with_none_and_their_standard_questions(root: Path) -> None:
    first = raise_one(root, "tax")
    withdrawn = raise_one(root, "cut_off")
    queries.set_status(run(root), "acme", [withdrawn["query_id"]], "withdrawn", note="dup")
    result = inquiries.checklist(run(root), "acme")
    data = {d["topic"]: d for d in result["topics"]}
    assert result["list"] == "fin's standard list (templates/fdd/inquiries.toml)"
    assert list(data) == list(INQUIRY_TOPICS)
    assert data["tax"]["active"]
    assert data["tax"]["standard"] == []
    assert [q["query_id"] for q in data["tax"]["queries"]] == [first["query_id"]]
    assert not data["cut_off"]["active"]
    assert data["cut_off"]["standard"]
    assert data["revenue_recognition"]["queries"] == []
    assert data["revenue_recognition"]["standard"]
    text = inquiries.format_checklist(result)
    assert "tax: 1 inquiries" in text
    assert "cut_off: none yet" in text
    assert text.startswith("questions from fin's standard list")


def test_a_list_in_the_data_folder_is_drafted_from_and_named(root: Path) -> None:
    own = confirmed_file(
        root, "inquiries", '[tax]\nquestions = ["Which tax years are still open?"]\n'
    )

    result = inquiries.checklist(run(root), "acme")

    data = {d["topic"]: d for d in result["topics"]}
    assert result["list"] == "the data folder's list (templates/inquiries.toml)"
    assert result["path"] == str(own)
    assert data["tax"]["standard"] == ["Which tax years are still open?"]
    assert data["cut_off"]["standard"] == []
    text = inquiries.format_checklist(result)
    assert "questions from the data folder's list" in text
    assert "  standard: Which tax years are still open?" in text


@pytest.mark.parametrize(
    "body", ['[weather]\nquestions = ["x"]\n', "[tax]\nquestions = []\n", "[tax\n"]
)
def test_a_bad_list_in_the_data_folder_stops_with_e910(root: Path, body: str) -> None:
    confirmed_file(root, "inquiries", body)

    fin_run = run(root)
    with pytest.raises(FinError) as caught:
        inquiries.checklist(fin_run, "acme")

    assert caught.value.code == "E910"
    assert "inquiries.toml" in str(caught.value)


def test_collect_is_the_report_data_function(root: Path) -> None:
    row = raise_one(root)
    with connect(company_db_path(root, "acme")) as con:
        engagement = open_engagement_row(con)
        assert engagement is not None
        data = inquiries.collect(con, engagement["engagement_id"], ("tax", "other"))
    assert [d["topic"] for d in data] == ["tax", "other"]
    assert data[0]["queries"][0]["query_id"] == row["query_id"]
    assert not data[1]["active"]


def test_standard_template_uses_only_configured_topics(tmp_path: Path) -> None:
    topics = INQUIRY_TOPICS
    assert set(inquiries.standard_questions(topics)) == set(topics)
    bad = tmp_path / "t.toml"
    bad.write_text('[weather]\nquestions = ["x"]\n', encoding="utf-8")
    with pytest.raises(FinError) as caught:
        inquiries.standard_questions(topics, bad)
    assert caught.value.code == "E910"
    bad.write_text("[tax]\nquestions = []\n", encoding="utf-8")
    with pytest.raises(FinError):
        inquiries.standard_questions(topics, bad)


def topics_rule(root: Path, value: str) -> ActionResult:
    new = NewEntry("our topics", "these are our inquiry topics", "queries", "all",
                   "inquiry_topics", value)  # fmt: skip
    return playbook.add_entry(root, new, via="cli", actor=USER)


def test_the_inquiry_topics_are_a_playbook_rule(root: Path) -> None:
    assert inquiries.inquiry_topics(root, "acme") == INQUIRY_TOPICS
    with pytest.raises(FinError) as caught:
        raise_one(root, "legal")
    assert caught.value.code == "E910"
    assert "(the playbook rule inquiry_topics: revenue_recognition, cut_off," in str(caught.value)

    assert topics_rule(root, "tax, legal").lines[0] == "P-001 added: our topics"

    assert inquiries.inquiry_topics(root, "acme") == ("tax", "legal")
    assert raise_one(root, "legal")["topic"] == "legal"


@pytest.mark.parametrize("value", ["tax, tax", "Tax", ""])
def test_inquiry_topics_must_be_different_lower_case_names(root: Path, value: str) -> None:
    result = topics_rule(root, value)

    assert (result.ok, result.code) == (False, "E710")
    assert inquiries.inquiry_topics(root, "acme") == INQUIRY_TOPICS


def test_topic_cannot_be_mixed_with_amount_or_source() -> None:
    assert check_raise_options(None, None, (None, "FY24", None, None), "tax") == []
    for manual, finding, items in (
        ((1, None, None, None), None, None),
        ((None,) * 4, 3, None),
        ((None, None, None, "s"), None, None),
        ((None,) * 4, None, "1"),
    ):
        with pytest.raises(typer.BadParameter):
            check_raise_options(items, finding, manual, "tax")  # type: ignore[arg-type]


def test_export_names_the_topic_and_leaves_out_the_amount(root: Path) -> None:
    row = raise_one(root, period="FY24")
    queries.set_status(run(root), "acme", [row["query_id"]], "approved")
    with connect(company_db_path(root, "acme")) as con:
        engagement = open_engagement_row(con)
        assert engagement is not None
        [issue] = export_data.approved_issues(con, "acme", engagement)
        unmask = export_data.Unmasker(con)
    assert issue.title == "FY24 tax"
    email = export_docs.email_text("acme", [issue], unmask)
    assert f"{issue.query_id}. FY24 tax\n" in email
    assert "₹" not in email
    assert "Are there open tax notices?" in email

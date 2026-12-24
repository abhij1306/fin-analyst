"""The decision playbook (SPEC-22 section 0): resolution order with the source named, each refusal
(E710-E713) at the function, a withdrawn or proposed entry never used, a hand edit detected, and
the audit row of each change. Synthetic entries in a small data folder."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fin.actor import CLAUDE, USER
from fin.audit.errors import (
    PlaybookEntryInvalid,
    PlaybookUnreadable,
)
from fin.audit.logger import Run
from fin.cli import app
from fin.db.conn import connect
from fin.paths import audit_db_path, playbook_path
from fin.playbook import entries, rule
from fin.playbook.entries import NewEntry
from fin.playbook.rules import parse_value
from fin.playbook.store import dump, load, parse
from fin.services import playbook as services
from tests.engagement_root import engagement_root

DAY = "2026-11-30"


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_root(tmp_path_factory.mktemp("playbook"))


def add(root: Path, scope: str = "all", **given: str) -> list[str]:
    fields = {"decision": "Recognise revenue by contract year", "words": "use yearly slices"}
    fields |= {"topic": "revenue", "rule": "revenue_timing", "value": "annual_slices"}
    new = NewEntry(scope=scope, date=DAY, **(fields | given))
    result = services.add_entry(root, new, via="cli", actor=USER)
    assert result.ok, result.lines
    return result.lines


def changes(root: Path) -> list[tuple[str, str, str, bool, str | None]]:
    with connect(audit_db_path(root)) as con:
        return con.execute(
            "SELECT item, action, actor, on_request, backup_path FROM item_changes "
            "ORDER BY recorded_at, item"
        ).fetchall()


def test_the_engagement_entry_wins_over_an_all_entry_over_the_default(root: Path) -> None:
    add(root)
    add(root, "acme", value="service_days", words="for acme, by service day")

    acme = rule(root, "acme", "revenue_timing")
    every = rule(root, None, "revenue_timing")
    default = rule(root, "acme", "books_end_days")

    assert (acme.value, acme.entry, acme.source) == (
        "service_days",
        "P-002",
        f"playbook P-002, the user's words, {DAY}",
    )
    assert (every.value, every.entry) == ("annual_slices", "P-001")
    assert (default.value, default.entry, default.source) == (31, None, "fin's default")


def test_a_proposed_or_withdrawn_entry_is_never_used(root: Path, tmp_path: Path) -> None:
    add(root, rule="size_bands", value="5000000, 20000000", topic="customers")
    document = tmp_path / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    proposals = tmp_path / "p.json"
    item = {
        "decision": "Close within 5%",
        "words": "within 5 percent is close",
        "topic": "sources",
        "section": "section 2",
        "rule": "claim_close_pct",
        "value": "0.05",
    }
    proposals.write_text(json.dumps([item]), encoding="utf-8")
    assert services.propose_entries(root, proposals, document, via="cli", actor=CLAUDE).ok

    before = rule(root, "acme", "size_bands")
    proposed_only = services.withdraw_entry(root, "P-002", "not this", via="cli", actor=USER)
    services.withdraw_entry(root, "P-001", "drop the bands", via="cli", actor=USER)

    assert (proposed_only.ok, proposed_only.code) == (False, "E711")
    assert "only a confirmed entry is withdrawn" in proposed_only.message  # type: ignore[union-attr]
    assert [e.status for e in load(root).entries] == ["withdrawn", "proposed"]

    assert before.value == (5000000, 20000000)
    assert rule(root, "acme", "size_bands").source == "fin's default"
    assert rule(root, "acme", "claim_close_pct").value == Decimal("0.01")


def test_add_without_the_users_words_is_refused_at_the_function(root: Path) -> None:
    new = NewEntry("Use the lower figure", "   ", "sources", "all")
    run = Run("playbook add", {}, root)

    with pytest.raises(PlaybookEntryInvalid, match="give the words"):
        entries.add(run, new, actor=CLAUDE)
    assert not playbook_path(root).exists()


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"topic": "pricing"}, "unknown topic 'pricing'"),
        ({"value": "monthly"}, "'monthly' is not a value of revenue_timing"),
        ({"rule": "margin_floor"}, "unknown rule 'margin_floor'"),
        ({"scope": "nobody"}, "unknown scope 'nobody'"),
        ({"date": "30/11/2026"}, "date '30/11/2026' is not YYYY-MM-DD"),
        ({"rule": "", "value": "6"}, "a value needs the rule"),
    ],
)
def test_an_entry_that_is_not_valid_is_refused_with_e710(
    root: Path, given: dict[str, str], said: str
) -> None:
    fields = {"decision": "d", "words": "w", "topic": "revenue", "scope": "all"}
    fields |= {"rule": "revenue_timing", "value": "annual_slices"}
    new = NewEntry(**(fields | given))
    run = Run("playbook add", {}, root)

    with pytest.raises(PlaybookEntryInvalid, match=said):
        entries.add(run, new, actor=USER)


def test_a_second_entry_for_the_same_rule_needs_replaces_and_a_withdrawn_one_cannot_be_replaced(
    root: Path,
) -> None:
    add(root)
    clash = services.add_entry(
        root, NewEntry("d", "w", "revenue", "all", "revenue_timing", "service_days"),
        via="cli", actor=USER,
    )  # fmt: skip
    lines = add(root, value="service_days", replaces="P-001")
    stale = services.add_entry(
        root, NewEntry("d", "w", "other", "all", replaces="P-001"), via="cli", actor=USER
    )

    assert clash.code == "E710"
    assert "P-001 already sets revenue_timing" in clash.lines[-1]
    assert lines[:2] == ["P-002 added: Recognise revenue by contract year",
                     "P-001 withdrawn: Recognise revenue by contract year"]  # fmt: skip
    assert stale.code == "E710"
    assert "--replaces P-001 is withdrawn" in stale.lines[-1]
    assert rule(root, None, "revenue_timing").value == "service_days"


def test_a_rules_value_needs_only_the_scope_the_rule_the_value_and_the_users_words(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    said = ["playbook", "add", "--scope", "all", "--rule", "query_threshold", "--value", "0"]
    result = CliRunner().invoke(app, [*said, "--words", "query every difference"])
    bare = services.add_entry(root, NewEntry("", "w", "", "all"), via="cli", actor=USER)

    assert result.exit_code == 0, result.output
    entry = load(root).entries[-1]
    assert (entry.decision, entry.topic, entry.words) == (
        "query_threshold = 0", "other", "query every difference"
    )  # fmt: skip
    assert rule(root, None, "query_threshold").value == 0
    assert bare.code == "E710"
    assert "give the decision" in bare.lines[-1]


@pytest.mark.parametrize(
    ("text", "value"), [("0", "0"), ("1,00,000.50", "100000.50"), ("12.345", None), ("-1", None)]
)
def test_the_query_threshold_is_rupees_of_0_or_more_to_the_paisa(
    text: str, value: str | None
) -> None:
    if value is None:
        with pytest.raises(PlaybookEntryInvalid, match="at most 2 decimal places"):
            parse_value("query_threshold", text)
    else:
        assert parse_value("query_threshold", text) == Decimal(value)


def test_an_unknown_id_or_a_change_not_allowed_is_e711(root: Path) -> None:
    add(root)

    unknown = services.decide_entries(root, ["P-009"], "confirmed", via="cli", actor=USER)
    confirmed = services.decide_entries(root, ["1"], "confirmed", via="cli", actor=USER)
    bad = services.withdraw_entry(root, "first", "no", via="cli", actor=USER)

    assert (unknown.code, confirmed.code, bad.code) == ("E711", "E711", "E711")
    assert "P-001 is confirmed; only a proposed entry is confirmed" in confirmed.lines[-1]


def test_a_playbook_that_cannot_be_read_is_e712_naming_the_line(root: Path) -> None:
    add(root)
    text = playbook_path(root).read_text(encoding="utf-8")
    playbook_path(root).write_text(text.replace('topic = "revenue"', 'topic = "pricing"'), "utf-8")

    with pytest.raises(PlaybookUnreadable) as caught:
        load(root)

    line = text.splitlines().index("[[entry]]") + 1
    assert caught.value.message.startswith(f"playbook.toml line {line}: entry 1: topic 'pricing'")
    playbook_path(root).write_text("[[entry]\n", "utf-8")
    with pytest.raises(PlaybookUnreadable, match="at line 1"):
        load(root)


def test_a_hand_edit_setting_a_rule_twice_or_adding_a_stray_key_is_e712_naming_the_line(
    root: Path,
) -> None:
    add(root)
    path = playbook_path(root)
    text = path.read_text(encoding="utf-8")
    twin = text[text.index("[[entry]]") :].replace('id = "P-001"', 'id = "P-002"')
    path.write_text(f"{text}\n{twin}", "utf-8")

    with pytest.raises(PlaybookUnreadable, match="entry 2: P-001 already sets revenue_timing"):
        load(root)

    stray = text.replace("\n[[entry]]", 'note = "x"\n\n[[entry]]', 1)
    path.write_text(stray, "utf-8")
    line = stray.splitlines().index('note = "x"') + 1
    with pytest.raises(PlaybookUnreadable, match=f"line {line}: holds something other"):
        load(root)


def test_a_playbook_deleted_after_fin_wrote_it_is_shown_as_edited_outside_fin(root: Path) -> None:
    before = services.show(root, None)["edited_outside_fin"]
    add(root)
    playbook_path(root).unlink()

    assert before is False
    assert services.show(root, None)["edited_outside_fin"] is True


def test_a_proposals_file_with_an_entry_refused_is_e713_naming_it(
    root: Path, tmp_path: Path
) -> None:
    document = tmp_path / "playbook.docx"
    document.write_bytes(b"doc")
    proposals = tmp_path / "p.json"
    good = {"decision": "d", "words": "w", "topic": "queries", "section": "page 3"}
    proposals.write_text(json.dumps([good, good | {"words": ""}]), encoding="utf-8")

    result = services.propose_entries(root, proposals, document, via="cli", actor=CLAUDE)
    missing = services.propose_entries(root, proposals, tmp_path / "x", via="cli", actor=CLAUDE)

    assert result.code == "E713"
    assert "entry 2 of p.json: give the words" in result.lines[-1]
    assert missing.code == "E713"
    assert not playbook_path(root).exists()
    assert not (root / "playbook").exists()


def test_proposals_are_kept_with_their_document_and_decided_by_the_user(
    root: Path, tmp_path: Path
) -> None:
    document = tmp_path / "policy.md"
    document.write_text("# Policy", encoding="utf-8")
    proposals = tmp_path / "p.json"
    item = {"decision": "Ask before using a management figure", "words": "always ask me",
            "topic": "sources", "section": "section 4", "scope": "acme"}  # fmt: skip
    proposals.write_text(json.dumps([item, item | {"section": "section 5"}]), encoding="utf-8")

    assert services.propose_entries(root, proposals, document, via="cli", actor=USER).ok
    services.decide_entries(root, ["P-001"], "confirmed", via="cli", actor=USER)
    services.decide_entries(root, ["P-002"], "rejected", via="cli", actor=USER)
    first, second = load(root).entries

    assert (first.status, first.actor, first.decided_by) == ("confirmed", CLAUDE, USER)
    assert (first.scope, first.engagement, first.source) == ("acme", 1, "policy.md, section 4")
    assert second.status == "rejected"
    assert first.document is not None
    assert (root / first.document).read_text(encoding="utf-8") == "# Policy"
    assert [c[:4] for c in changes(root)] == [
        ("P-001", "proposed", CLAUDE, False),
        ("P-002", "proposed", CLAUDE, False),
        ("P-001", "confirmed", USER, False),
        ("P-002", "rejected", USER, False),
    ]


def test_each_change_is_backed_up_and_recorded_with_the_entry(root: Path) -> None:
    add(root)
    services.withdraw_entry(root, "P-001", "not any more", via="cli", actor=CLAUDE)

    rows = changes(root)
    with connect(audit_db_path(root)) as con:
        [(entry,)] = con.execute(
            "SELECT detail FROM item_changes WHERE action = 'withdrawn'"
        ).fetchall()

    assert [r[:4] for r in rows] == [
        ("P-001", "added", USER, False),
        ("P-001", "withdrawn", CLAUDE, True),
    ]
    assert rows[0][4] is None
    assert rows[1][4] is not None
    assert (root / rows[1][4]).is_file()
    assert json.loads(entry)["withdrawn_words"] == "not any more"
    assert load(root).entries[0].status == "withdrawn"


def test_a_hand_edit_is_read_and_shown_until_the_next_change_through_fin(root: Path) -> None:
    add(root)
    clean = services.show(root, "acme")["edited_outside_fin"]
    path = playbook_path(root)
    path.write_text(path.read_text(encoding="utf-8").replace("yearly", "annual"), "utf-8")

    edited = services.show(root, "acme")
    add(root, rule="late_billing_months", value="9", topic="revenue")

    assert clean is False
    assert edited["edited_outside_fin"] is True
    assert edited["in_force"][0]["words"] == "use annual slices"
    assert services.show(root, "acme")["edited_outside_fin"] is False


def test_the_file_reads_back_what_was_written(root: Path) -> None:
    add(root, words='she said "no" \\ then\n\tleft \x7f, ₹ lakhs')
    [entry] = load(root).entries

    assert entry.words == 'she said "no" \\ then\n\tleft \x7f, ₹ lakhs'
    assert parse(dump([entry]), "x") == (entry,)


def test_show_names_the_rule_sources_and_the_settings_an_entry_names(root: Path) -> None:
    add(root, decision="Keep the display unit as configured", rule="", value="",
        topic="queries")  # fmt: skip

    data = services.show(root, "acme", topic="queries")
    text = "\n".join(services.format_show(data, full=True))

    [entry] = data["in_force"]
    where = "config.toml [display] unit"
    assert {"name": "display unit", "value": "millions (INR Mn)", "where": where} in entry[
        "settings"
    ]
    assert "  revenue_timing = service_days (fin's default)" in text
    assert "  query_threshold = 100000.00 (fin's default)" in text
    assert services.show(root, "acme", topic="revenue")["in_force"] == []

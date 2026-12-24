"""Diligence decisions and their evidence, on synthetic rows: a withdrawn query or a resolved
finding cannot back an accepted adjustment and shows as an open item; classifications do not change
once the latest engagement is closed; a rejected ledger or related-party link is not confirmed; a
query on a finding outside the engagement is E881; a refused answer leaves no archive copy; a
provision ledger missing from the trial balance is unknown, not zero."""

from pathlib import Path

import pytest

from fin.actor import USER
from fin.audit.errors import (
    DiligenceChangeRefused,
    EngagementState,
    InvalidMapping,
    QueryPeriodInvalid,
    RelatedPartyLinkInvalid,
)
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import adjustments, gates, ledgers, netdebt, open_items, provisions, queries
from fin.disclosures import related
from fin.fdd import tax_ledgers
from fin.ids import parse
from fin.paths import archive_dir, company_db_path
from fin.services.decisions import decide_adjustments
from fin.services.diligence import Answer, answer_query
from tests.engagement_root import engagement_root
from tests.fdd_bsheet_fixtures import seed
from tests.helpers import execute, run


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return engagement_root(tmp_path)


def add_query(root: Path, status: str) -> int:
    [(query_id,)] = execute(
        root,
        "INSERT INTO accountant_queries (engagement_id, origin, question, sources, status, "
        "created_run_id, created_at, status_run_id, status_at) VALUES (1, 'manual', 'Why?', "
        "'a.xlsx PL!C7', ?, 'r0', now(), 'r0', now()) RETURNING query_id",
        [status],
    )
    return int(query_id)


def add_finding(root: Path, status: str, period: str = "FY25") -> int:
    [(finding_id,)] = execute(
        root,
        "INSERT INTO findings (check_name, finding, scope, period, difference, status, run_id, "
        "recorded_at, status_run_id, status_at) VALUES ('cross_document', 'differs', "
        "'standalone', ?, 5, ?, 'r0', now(), 'r0', now()) RETURNING finding_id",
        [period, status],
    )
    return int(finding_id)


def add_adjustment(
    root: Path, status: str, query_id: int | None = None, finding_id: int | None = None
) -> int:
    [(adj_id,)] = execute(
        root,
        "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
        "revenue_effect, "
        "cost_effect, description, query_id, finding_id, status, created_run_id, created_at, "
        "status_run_id, status_at) VALUES (1, 'FY25', 'standalone', 'normalisation', 'both', 10, "
        "0, -10, "
        "'one-off', ?, ?, ?, 'r0', now(), 'r0', now()) RETURNING adj_id",
        [query_id, finding_id, status],
    )
    return int(adj_id)


def evidence_items(root: Path) -> list[str]:
    with connect(company_db_path(root, "acme")) as con:
        found = open_items.items(con, "acme", 1)
    return [x for x in found if "evidence" in x]


@pytest.mark.parametrize("dead", ["query", "finding"])
def test_a_withdrawn_query_or_a_resolved_finding_cannot_back_an_accepted_adjustment(
    root: Path, monkeypatch: pytest.MonkeyPatch, dead: str
) -> None:
    monkeypatch.setattr(gates, "require", lambda *args, **kwargs: None)
    if dead == "query":
        adj_id = add_adjustment(root, "proposed", query_id=add_query(root, "withdrawn"))
    else:
        adj_id = add_adjustment(root, "proposed", finding_id=add_finding(root, "resolved"))

    fin_run = run(root)
    with pytest.raises(DiligenceChangeRefused, match="has no live evidence") as refused:
        adjustments.decide(fin_run, "acme", [adj_id], "accepted")

    assert refused.value.code == "E805"
    assert execute(root, "SELECT status FROM adjustments") == [("proposed",)]
    live = add_adjustment(root, "proposed", query_id=add_query(root, "sent"))
    [accepted] = adjustments.decide(run(root), "acme", [live], "accepted")
    assert accepted["status"] == "accepted"


def test_withdrawing_the_query_or_resolving_the_finding_shows_an_open_item(
    root: Path,
) -> None:
    query_id = add_query(root, "sent")
    finding_id = add_finding(root, "open")
    add_adjustment(root, "accepted", query_id=query_id)
    second = add_adjustment(root, "accepted", finding_id=finding_id)
    assert evidence_items(root) == []

    execute(root, "UPDATE accountant_queries SET status = 'withdrawn'")
    execute(root, "UPDATE findings SET status = 'superseded'")

    [text] = evidence_items(root)
    assert text.startswith(f"accepted adjustments whose evidence is withdrawn: #1, #{second} ")


def add_classifications(root: Path) -> None:
    execute(
        root,
        "INSERT INTO ledger_accounts (ledger, status, account, confidence, reason, run_id, "
        "changed_at) VALUES ('Debtors', 'proposed', 'trade_receivables', 0.9, 'name', 'r0', now())",
    )
    execute(
        root,
        "INSERT INTO netdebt_classes (ledger, debt_class, status, reason, run_id, changed_at) "
        "VALUES ('Term Loan', 'debt', 'proposed', 'name', 'r0', now())",
    )
    execute(
        root,
        "INSERT INTO tax_ledgers (ledger, status, tax_class, reason, run_id, changed_at) "
        "VALUES ('GST Output', 'proposed', 'gst_output', 'name', 'r0', now())",
    )


def test_classifications_do_not_change_once_the_latest_engagement_is_closed(root: Path) -> None:
    add_classifications(root)
    execute(root, "UPDATE engagement SET status = 'closed'")
    decisions = [
        lambda: ledgers.confirm(run(root), "acme", [1], actor=USER),
        lambda: ledgers.reject(run(root), "acme", [1], actor=USER),
        lambda: netdebt.decide(run(root), "acme", [1], "confirmed"),
        lambda: tax_ledgers.confirm(run(root), "acme", [1], actor=USER),
        lambda: tax_ledgers.reject(run(root), "acme", [1], actor=USER),
    ]
    for decide in decisions:
        with pytest.raises(EngagementState) as refused:
            decide()
        assert refused.value.code == "E803"
    assert execute(root, "SELECT status FROM ledger_accounts") == [("proposed",)]
    assert execute(root, "SELECT status FROM netdebt_classes") == [("proposed",)]
    assert execute(root, "SELECT status FROM tax_ledgers") == [("proposed",)]


def test_without_any_engagement_classifications_are_decided_as_before(root: Path) -> None:
    add_classifications(root)
    execute(root, "DELETE FROM engagement")

    ledgers.confirm(run(root), "acme", [1], actor=USER)
    netdebt.decide(run(root), "acme", [1], "confirmed")
    tax_ledgers.confirm(run(root), "acme", [1], actor=USER)

    assert execute(root, "SELECT status FROM ledger_accounts") == [("confirmed",)]
    assert execute(root, "SELECT status FROM netdebt_classes") == [("confirmed",)]
    assert execute(root, "SELECT status FROM tax_ledgers") == [("confirmed",)]


def test_a_rejected_ledger_or_related_party_link_is_not_confirmed(root: Path) -> None:
    execute(
        root,
        "INSERT INTO ledger_accounts (ledger, status, account, reason, run_id, changed_at) "
        "VALUES ('Debtors', 'rejected', 'trade_receivables', 'name', 'r0', now())",
    )
    execute(
        root,
        "INSERT INTO related_party_links (engagement_id, party, link_kind, target, status, "
        "reason, run_id, changed_at) VALUES (1, 'Party A', 'customer', 'CUST-0001', 'rejected', "
        "'name', 'r0', now())",
    )

    fin_run = run(root)
    with pytest.raises(InvalidMapping, match="is rejected"):
        ledgers.confirm(fin_run, "acme", [1], actor=USER)
    fin_run = run(root)
    with pytest.raises(RelatedPartyLinkInvalid, match="only a proposed link") as refused:
        related.decide(fin_run, "acme", [1], "confirmed", actor=USER)

    assert refused.value.code == "E941"
    assert execute(root, "SELECT status FROM ledger_accounts") == [("rejected",)]
    assert execute(root, "SELECT status FROM related_party_links") == [("rejected",)]


def test_a_query_on_a_finding_outside_the_engagement_periods_is_e881(root: Path) -> None:
    finding_id = add_finding(root, "open", period="FY24")

    fin_run = run(root)
    with pytest.raises(QueryPeriodInvalid, match="not a period of the open engagement") as refused:
        queries.raise_from_finding(fin_run, "acme", finding_id, "Why does it differ?")

    assert refused.value.code == "E881"
    assert execute(root, "SELECT count(*) FROM accountant_queries") == [(0,)]


def test_a_refused_answer_leaves_no_archived_reply(root: Path, tmp_path: Path) -> None:
    query_id = add_query(root, "draft")
    reply = tmp_path / "reply.txt"
    reply.write_text("It was a one-off fee.", encoding="utf-8")

    result = answer_query(
        root, "acme", query_id, Answer(text=None, file=reply), via="cli", actor=USER
    )

    assert result.code == "E805"
    folder = archive_dir(root, "acme")
    assert not folder.exists() or list(folder.iterdir()) == []
    assert execute(root, "SELECT status, answer FROM accountant_queries") == [("draft", None)]


def test_a_confirmed_provision_ledger_missing_from_the_trial_balance_is_unknown_not_zero(
    root: Path,
) -> None:
    path = company_db_path(root, "acme")
    path.unlink()
    ensure_database(path, "company")
    gratuity = provisions.gratuity_rules(root, "acme")
    with connect(path, write=True) as con:
        seed(con)
        con.execute(
            "INSERT INTO provision_ledgers (ledger, kind, status, reason, run_id, changed_at) "
            "VALUES ('Gratuity Fund (old)', 'gratuity', 'confirmed', 'name', 'r0', now())"
        )
        rows = con.execute(
            "SELECT period, provision_inr, ledgers, confirmed_ledgers FROM provision_balances "
            "WHERE kind = 'gratuity' ORDER BY period"
        ).fetchall()
        absent = provisions.collect(con, gratuity)["absent"]

    assert rows
    assert all(r[1:] == (None, 0, 1) for r in rows)
    assert sorted((a["period"], a["kind"]) for a in absent) == [(r[0], "gratuity") for r in rows]


def test_a_period_with_only_some_confirmed_provision_ledgers_is_listed_with_its_count(
    root: Path,
) -> None:
    path = company_db_path(root, "acme")
    path.unlink()
    ensure_database(path, "company")
    gratuity = provisions.gratuity_rules(root, "acme")
    with connect(path, write=True) as con:
        seed(con)
        for ledger in ("Gratuity Payable", "Gratuity Fund (old)"):
            con.execute(
                "INSERT INTO provision_ledgers (ledger, kind, status, reason, run_id, changed_at) "
                "VALUES (?, 'gratuity', 'confirmed', 'name', 'r0', now())",
                [ledger],
            )
        absent = provisions.collect(con, gratuity)["absent"]

    assert [(a["period"], a["ledgers"], a["confirmed_ledgers"]) for a in absent] == [
        ("FY24", 1, 2),
        ("FY25", 1, 2),
    ]


def test_an_accepted_adjustment_is_withdrawn_with_a_reason_and_leaves_adjusted_ebitda(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gates, "require", lambda *args, **kwargs: None)
    query_id = add_query(root, "sent")
    for status in ("proposed", "proposed", "rejected", "proposed"):
        add_adjustment(root, status, query_id=query_id)
    how = {"via": "cli", "actor": USER}
    decide_adjustments(root, "acme", parse(["1-4"]), "accepted", **how)
    states = "SELECT status, reason FROM adjustments ORDER BY adj_id"
    assert execute(root, states)[:2] == [("accepted", None), ("accepted", None)]
    assert execute(root, states)[2:] == [("rejected", None), ("accepted", None)]

    fin_run = run(root)
    with pytest.raises(DiligenceChangeRefused, match="`fin adjust withdraw acme 1 --reason"):
        adjustments.decide(fin_run, "acme", [1], "rejected", "no")
    decide_adjustments(root, "acme", parse(["1-2"]), "withdrawn", reason="wrong year", **how)

    said = ("rejected", "withdrawn after it was accepted: wrong year")
    assert execute(root, states) == [said, said, ("rejected", None), ("accepted", None)]

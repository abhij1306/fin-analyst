"""Saved checks (SPEC-23 row 5, fin.checks, `fin check`): a proposal runs once, read-only, and
writes no flag or reconciliation; a statement that is not one SELECT is E720 and one naming
mask_values E810; a confirmed flag check runs in the forensic tests as check:<name> and a compare
check in the reconciliations, and their lines are raised as queries; a name is used once, so a
changed SQL text is a new check. On the mock company (tests/unit/forensic_mock.py)."""

from pathlib import Path
from typing import Any

import pytest

from fin.actor import CLAUDE, USER
from fin.audit.errors import (
    ForensicFlagUnknown,
    MaskedTableRead,
    SavedCheckInvalid,
    SavedCheckUnknown,
    SqlFailed,
)
from fin.audit.logger import Run
from fin.checks import decide, list_checks, propose, proposed_count
from fin.db.conn import connect
from fin.diligence.gates import gate_status
from fin.forensic.handoff import raise_from_flags
from fin.paths import company_db_path
from fin.query.write import write_sql
from fin.reconcile.items import raise_from_items
from fin.reconcile.saved_checks import run_check
from fin.services import forensic as services
from tests.unit import forensic_mock as fm

pytestmark = pytest.mark.timeout(240)
CO = fm.COMPANY
FLAGS = (
    "SELECT s.period, e.file_id, e.sheet, e.\"row\", 'a large debit' AS description, "
    "e.debit AS amount, e.ledger, e.voucher_no FROM ledger_entries e JOIN source_files s "
    "USING (file_id) WHERE s.period = 'FY25' AND e.debit > 0 ORDER BY e.debit DESC LIMIT 3"
)
SIDE = (
    "SELECT s.period, e.ledger, sum(e.{0}) AS amount FROM ledger_entries e JOIN source_files s "
    "USING (file_id) WHERE s.period = 'FY25' GROUP BY ALL"
)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return fm.build(tmp_path_factory.mktemp("saved-checks") / "data", ("FY25",))


@pytest.fixture
def root(built: Path, tmp_path: Path) -> Path:
    return fm.copy(built, tmp_path / "data")


def run(root: Path) -> Run:
    return Run("check", {}, root)


def flag_check(root: Path, name: str = "large_debits", sql: str = FLAGS) -> dict[str, Any]:
    return propose(run(root), CO, name, form="flags", definition="The largest debits of FY25",
                   sql=sql, left=None, right=None, key=None, tolerance=None,
                   every_company=False, actor=CLAUDE)  # fmt: skip


def compare_check(root: Path) -> dict[str, Any]:
    return propose(run(root), CO, "debits_vs_credits", form="compare",
                   definition="Each ledger's debits against its credits", sql=None,
                   left=SIDE.format("debit"), right=SIDE.format("credit"), key="ledger",
                   tolerance="0", every_company=False, actor=CLAUDE)  # fmt: skip


def query_status(root: Path, query_id: int) -> str:
    with connect(company_db_path(root, CO)) as con:
        found = con.execute(
            "SELECT status FROM accountant_queries WHERE query_id = ?", [query_id]
        ).fetchone()
    assert found is not None
    return found[0]


def g2_inputs(root: Path) -> str:
    gates = gate_status(run(root), CO)["gates"]
    return next(g["input_hash"] for g in gates if g["gate"] == "G2")


def count(root: Path, sql: str) -> int:
    with connect(company_db_path(root, CO)) as con:
        return con.execute(sql).fetchone()[0]  # type: ignore[index]


def test_a_proposal_shows_its_rows_and_writes_no_flag_or_run(root: Path) -> None:
    found = flag_check(root)

    assert found["status"] == "proposed"
    assert found["test"] == "check:large_debits"
    assert found["preview"]["count"] == 3
    assert found["preview"]["periods"] == ["FY25"]
    assert all(r["source"] for r in found["preview"]["rows"])
    assert count(root, "SELECT count(*) FROM forensic_flags") == 0
    assert count(root, "SELECT count(*) FROM forensic_runs") == 0
    assert count(root, "SELECT count(*) FROM recon_runs") == 0
    assert proposed_count(root, CO) == 1


@pytest.mark.parametrize(
    ("sql", "error"),
    [
        ("DELETE FROM ledger_entries", SavedCheckInvalid),
        ("SELECT 'FY25' AS period, 'x' AS description", SavedCheckInvalid),
        ("SELECT * FROM mask_values", MaskedTableRead),
    ],
)
def test_a_statement_that_is_not_a_fitting_select_is_refused(
    root: Path, sql: str, error: type[Exception]
) -> None:
    with pytest.raises(error):
        flag_check(root, sql=sql)

    assert list_checks(root, CO) == []
    assert count(root, "SELECT count(*) FROM ledger_entries") > 0


def test_a_confirmed_flag_check_runs_with_the_tests_and_its_flags_are_queried(root: Path) -> None:
    flag_check(root)
    decider = run(root)
    with pytest.raises(SavedCheckUnknown):
        decide(decider, CO, "nothing_like_it", "confirmed", actor=USER)
    decided = decide(decider, CO, "large_debits", "confirmed", actor=USER)
    assert decided["status"] == "confirmed"
    with pytest.raises(SavedCheckUnknown):
        decide(decider, CO, "large_debits", "rejected", actor=USER)

    services.run_tests(root, CO, "check:large_debits", via="cli", actor=USER)

    flags = services.read_flags(run(root), root, CO, test="check:large_debits")
    assert len(flags) == 3
    assert {f["reason"] for f in flags} == {"a large debit"}
    over = [f["flag_id"] for f in flags if f["over_threshold"]][:1]
    assert over, "the largest debit is over the threshold"
    query = raise_from_flags(run(root), root, CO, over, "What are these entries?")
    assert query_status(root, query["query_id"]) == "draft"

    services.run_tests(root, CO, "check:large_debits", via="cli", actor=USER)

    with connect(company_db_path(root, CO)) as con:
        runs = con.execute(
            "SELECT forensic_run_id, list(flag_key ORDER BY flag_key) FROM forensic_flags "
            "WHERE test = 'check:large_debits' GROUP BY 1 ORDER BY 1"
        ).fetchall()
    assert len(runs) == 2
    assert runs[0][1] == runs[1][1], "a rerun gives each flag the same identity"


def test_a_proposed_check_runs_nowhere_until_the_user_confirms_it(root: Path) -> None:
    flag_check(root)
    compare_check(root)

    services.run_tests(root, CO, via="cli", actor=USER)

    assert services.read_flags(run(root), root, CO, test="check:large_debits") == []
    assert count(root, "SELECT count(*) FROM forensic_runs WHERE test LIKE 'check:%'") == 0
    with pytest.raises(SavedCheckUnknown):
        run_check(run(root), CO, "check:debits_vs_credits", "FY25")
    assert count(root, "SELECT count(*) FROM recon_runs WHERE name LIKE 'check:%'") == 0


def test_a_confirmed_compare_check_runs_with_the_reconciliations_and_is_queried(
    root: Path,
) -> None:
    proposed = compare_check(root)
    assert proposed["preview"]["differences"] > 0
    decide(run(root), CO, "debits_vs_credits", "confirmed", actor=USER)
    g2_before = g2_inputs(root)

    [result] = run_check(run(root), CO, "check:debits_vs_credits", "FY25")

    assert g2_inputs(root) == g2_before, "a saved check is not an input of G2 (R5)"

    assert result["name"] == "check:debits_vs_credits"
    with connect(company_db_path(root, CO)) as con:
        [item] = con.execute(
            "SELECT i.item_id FROM recon_items i JOIN recon_runs r USING (recon_id) "
            "WHERE r.name = 'check:debits_vs_credits' AND i.kind <> 'matched' "
            "ORDER BY abs(i.difference) DESC LIMIT 1"
        ).fetchall()
    query, _ = raise_from_items(run(root), CO, [item[0]], "Why do these differ?")
    assert query_status(root, query["query_id"]) == "draft"


def test_a_check_that_fails_to_run_is_named_and_the_others_still_run(root: Path) -> None:
    breaks = (
        "SELECT s.period, e.file_id, e.sheet, e.\"row\", 'a debit' AS description, "
        "CASE WHEN EXISTS (SELECT 1 FROM notes) THEN 0 ELSE e.debit END AS amount "
        "FROM ledger_entries e JOIN source_files s USING (file_id) "
        "WHERE s.period = 'FY25' AND e.debit > 0 ORDER BY e.debit DESC LIMIT 1"
    )
    flag_check(root)
    flag_check(root, "breaks_on_notes", breaks)
    for name in ("large_debits", "breaks_on_notes"):
        decide(run(root), CO, name, "confirmed", actor=USER)
    with connect(company_db_path(root, CO), write=True) as con:
        con.execute("INSERT INTO notes VALUES (1, 'a note', 'note.md')")

    result = services.run_tests(root, CO, via="cli", actor=USER)

    assert (result.ok, result.code) == (False, "E721")
    assert "breaks_on_notes" in result.message  # type: ignore[union-attr]
    assert len(services.read_flags(run(root), root, CO, test="check:large_debits")) == 3
    assert services.read_flags(run(root), root, CO, test="check:breaks_on_notes") == []
    assert count(root, "SELECT count(*) FROM forensic_runs WHERE test = 'je_round'") > 0
    assert f"fin check withdraw {CO} <name>" in result.message  # type: ignore[union-attr]


def test_a_withdrawn_check_stops_running_and_keeps_its_record_and_name(root: Path) -> None:
    flag_check(root)
    decide(run(root), CO, "large_debits", "confirmed", actor=USER)
    proposed_only = run(root)
    flag_check(root, "not_yet")
    with pytest.raises(SavedCheckUnknown, match="only a confirmed check is withdrawn"):
        decide(proposed_only, CO, "not_yet", "withdrawn", actor=USER)

    withdrawer = run(root)
    done = decide(withdrawer, CO, "large_debits", "withdrawn", actor=CLAUDE)
    result = services.run_tests(root, CO, via="cli", actor=USER)

    assert (done["status"], done["actor"], done["on_request"]) == ("withdrawn", CLAUDE, True)
    assert done["decided_run_id"] == withdrawer.run_id
    assert result.ok
    assert count(root, "SELECT count(*) FROM forensic_runs WHERE test = 'check:large_debits'") == 0
    assert [(c["name"], c["status"]) for c in list_checks(root, CO)] == [
        ("large_debits", "withdrawn"),
        ("not_yet", "proposed"),
    ]
    with pytest.raises(SavedCheckInvalid, match="large_debits"):
        flag_check(root)


def test_a_withdrawn_checks_flags_are_stale_and_raise_no_query(root: Path) -> None:
    flag_check(root)
    decide(run(root), CO, "large_debits", "confirmed", actor=USER)
    assert services.run_tests(root, CO, via="cli", actor=USER).ok
    before = services.read_flags(run(root), root, CO, test="check:large_debits")

    decide(run(root), CO, "large_debits", "withdrawn", actor=USER)
    after = services.read_flags(run(root), root, CO, test="check:large_debits")

    assert before and not any(f["stale"] for f in before)
    assert after and all(f["stale"] for f in after)
    with pytest.raises(ForensicFlagUnknown, match="not in a current run"):
        raise_from_flags(run(root), root, CO, [after[0]["flag_id"]], "Why was this paid?")


def test_a_name_is_used_once_so_a_changed_sql_is_a_new_check(root: Path) -> None:
    first = flag_check(root)
    changed = FLAGS.replace("LIMIT 3", "LIMIT 2")
    with pytest.raises(SavedCheckInvalid, match="large_debits"):
        flag_check(root, sql=changed)

    second = flag_check(root, "large_debits_two", changed)

    assert second["sha256"] != first["sha256"]
    assert [c["name"] for c in list_checks(root, CO)] == ["large_debits", "large_debits_two"]


def test_sql_write_does_not_change_saved_checks(root: Path) -> None:
    flag_check(root)
    writer = run(root)

    with pytest.raises(SqlFailed, match="saved checks"):
        write_sql(writer, CO, "UPDATE saved_checks SET status = 'confirmed'")

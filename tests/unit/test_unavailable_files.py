"""A file the user says the company does not have (`fin requests not-available`): gate G1 passes it
with the user's words, reopens when it is recorded, withdrawn or loaded, and every surface names the
gap; and a trial balance ledger that did not move needs no voucher."""

from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

from fin.actor import CLAUDE, USER
from fin.audit.errors import RequestItemInvalid
from fin.cli import app
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence import gates, requests, unavailable
from fin.paths import audit_db_path, company_db_path
from fin.report.make import make
from fin.services.plan import NOT_LOADED, format_plan, grouped, plan
from tests.request_fixtures import execute
from tests.tally_fixtures import VOUCHERS, write_ledger_vouchers, write_trial_balance
from tests.unit.recon_fixtures import load, make_template, map_all, run

WORDS = "the old server failed,  no parse ties"
GAP = "FY25: Ledger Vouchers not available: the old server failed, no parse ties"
KEY = ("ledger_vouchers", "FY25")


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = make_template(tmp_path_factory)
    ensure_database(audit_db_path(root), "audit")
    execute(root, "UPDATE engagement SET stub = NULL, stub_start = NULL, stub_end = NULL")
    return root


def g1(root: Path) -> dict[str, Any]:
    with connect(company_db_path(root, "acme")) as con:
        return gates.evaluate(gates.context(con, root, "acme"))[0]


def books(gate: dict[str, Any]) -> list[tuple[bool, str]]:
    return [
        (line["ok"], line["text"])
        for line in gate["checklist"]
        if "Ledger Vouchers" in line["text"] or "trial balance loaded" in line["text"]
    ]


def test_g1_passes_with_the_users_words_and_reopens_on_every_change(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    map_all(root)
    before = g1(root)
    assert [ok for ok, _ in books(before)] == [False]

    unavailable.record(run(root), "acme", *KEY, WORDS, actor=USER)
    recorded = g1(root)

    assert books(recorded) == [(True, GAP)]
    assert f"    pass: {GAP}" in gates.format_gate(recorded)
    assert recorded["input_hash"] != before["input_hash"]

    unavailable.withdraw(run(root), "acme", *KEY, actor=USER)
    assert (books(g1(root)), g1(root)["input_hash"]) == (books(before), before["input_hash"])

    unavailable.record(run(root), "acme", *KEY, WORDS, actor=USER)
    again = g1(root)
    load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", list(VOUCHERS)[:-1]), "ledger_vouchers")
    loaded = g1(root)

    assert books(loaded) == [
        (True, "FY25: trial balance and Ledger Vouchers loaded, every ledger in both")
    ]
    assert loaded["input_hash"] != again["input_hash"]


def test_an_approved_g1_reopens_when_the_record_is_withdrawn(root: Path) -> None:
    unavailable.record(run(root), "acme", *KEY, WORDS, actor=USER)
    assert books(g1(root))[1:] == [(True, GAP)]
    assert gates.approve(run(root), "acme", "G1")["state"] == "approved"

    unavailable.withdraw(run(root), "acme", *KEY, actor=USER)

    assert (g1(root)["state"], g1(root)["reason"]) == (
        "reopened",
        "changed since it was approved: source files",
    )


def test_only_the_recorded_file_passes(root: Path, tmp_path: Path) -> None:
    load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", ["Rent"]), "ledger_vouchers")
    execute(root, "UPDATE engagement SET stub = 'FY26-H1'")
    unavailable.record(run(root), "acme", "trial_balance", "FY26-H1", "not closed", actor=USER)

    lines = [(line["ok"], line["text"]) for line in g1(root)["checklist"]]

    assert (True, "FY26-H1: trial balance not available: not closed") in lines
    assert [text.split(" (")[0] for ok, text in lines if not ok] == [
        "FY25: no loaded trial balance",
        "FY26-H1: no loaded Ledger Vouchers",
    ]


def test_status_requests_and_the_report_name_the_gap(root: Path) -> None:
    assert plan(run(root), "acme")["not_available"] is None
    unavailable.record(run(root), "acme", *KEY, WORDS, actor=USER)

    found = plan(run(root), "acme")
    line = f"files the company does not have, as the user said: {GAP}"
    assert [format_plan(found, full)[0] for full in (True, False)] == [line, line]
    assert grouped(found)["not_available"] == line
    [vs_tb] = [r for r in found["reconciliations"] if r["name"] == "gl_vs_tb"]
    assert (vs_tb["state"], vs_tb["needs"]) == ("cannot run", NOT_LOADED)

    items = {r["item"]: r for r in requests.request_list(run(root), "acme")["items"]}
    assert items["ledger_vouchers"]["status"] == "missing"
    assert requests.format_item(items["ledger_vouchers"]).endswith(
        GAP.replace(": Ledger Vouchers", "")
    )
    assert items["trial_balance"]["not_available"] == {}
    sheet = load_workbook(requests.export(run(root), "acme"))["Requests"]
    said = {row[0]: row[8] for row in sheet.iter_rows(min_row=4, values_only=True)}
    assert " ".join(WORDS.split()) in str(said["ledger_vouchers"])
    assert said["trial_balance"] is None

    make(run(root), "acme")
    [report] = (root / "reports" / "acme").rglob("report.md")
    assert f"The company does not have these files, as the user said: {GAP}." in report.read_text()


def test_the_words_are_kept_with_who_and_when(root: Path) -> None:
    first = run(root)
    unavailable.record(first, "acme", *KEY, WORDS, actor=CLAUDE)
    second = run(root)
    unavailable.withdraw(second, "acme", *KEY, actor=USER)

    assert execute(
        root,
        "SELECT words, actor, on_request, run_id, recorded_at IS NOT NULL, withdrawn_by, "
        "withdrawn_run_id, withdrawn_at IS NOT NULL FROM unavailable_files",
    ) == [(" ".join(WORDS.split()), CLAUDE, True, first.run_id, True, USER, second.run_id, True)]


@pytest.mark.parametrize(
    ("kind", "period", "words", "message"),
    [
        ("ledger_vouchers", "FY25", "  ", "give the user's words"),
        ("payroll", "FY25", "none", "is not one of trial_balance, ledger_vouchers"),
        ("ledger_vouchers", "FY19", "none", "is not a period of the engagement"),
        ("trial_balance", "FY25", "none", "a file is loaded"),
    ],
)
def test_a_record_that_cannot_stand_is_e884(
    root: Path, tmp_path: Path, kind: str, period: str, words: str, message: str
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    fin_run = run(root)

    with pytest.raises(RequestItemInvalid, match=message):
        unavailable.record(fin_run, "acme", kind, period, words, actor=USER)

    assert execute(root, "SELECT count(*) FROM unavailable_files") == [(0,)]


def test_a_file_read_again_for_another_period_leaves_its_first_one_without_a_file(
    root: Path, tmp_path: Path
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    execute(root, "UPDATE source_files SET status = 'superseded'")

    unavailable.record(run(root), "acme", "trial_balance", "FY25", "none kept", actor=USER)

    with connect(company_db_path(root, "acme")) as con:
        assert [gap.period for gap in unavailable.in_force(con, 1)] == ["FY25"]


def test_a_second_record_and_a_withdrawal_of_none_are_e884(root: Path) -> None:
    fin_run = run(root)
    with pytest.raises(RequestItemInvalid, match="not recorded as not available"):
        unavailable.withdraw(fin_run, "acme", *KEY, actor=USER)
    unavailable.record(run(root), "acme", *KEY, WORDS, actor=USER)
    with pytest.raises(RequestItemInvalid, match="already recorded"):
        unavailable.record(fin_run, "acme", *KEY, "again", actor=USER)


def test_the_command_takes_words_or_withdraw(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    (root / "logs").mkdir(exist_ok=True)
    base = ["requests", "not-available", "acme", *KEY]

    refused = [
        CliRunner().invoke(app, base + more).exit_code
        for more in ([], ["--words", "x", "--withdraw"])
    ]
    done = CliRunner().invoke(app, [*base, "--words", WORDS])
    back = CliRunner().invoke(app, [*base, "--withdraw"])

    assert refused == [2, 2]
    assert (done.exit_code, back.exit_code) == (0, 0)
    assert GAP in done.output
    assert "FY25: Ledger Vouchers: no longer recorded as not available" in back.output


@pytest.mark.parametrize(("opening", "ok"), [(500000, True), (499999, False), (None, False)])
def test_a_ledger_that_did_not_move_needs_no_voucher(
    root: Path, tmp_path: Path, opening: int | None, ok: bool
) -> None:
    load(root, write_trial_balance(tmp_path / "tb.xlsx"), "trial_balance")
    moved = [name for name in list(VOUCHERS)[:-1] if name != "Share Capital"]
    load(root, write_ledger_vouchers(tmp_path / "lv.xlsx", moved), "ledger_vouchers")
    execute(
        root,
        "UPDATE trial_balance SET opening_debit = CASE WHEN ? IS NOT NULL THEN 0 END, "
        "opening_credit = ? WHERE ledger = 'Share Capital'",
        [opening, opening],
    )

    [(passes, text)] = books(g1(root))

    assert passes is ok
    assert text.startswith(
        "FY25: trial balance and Ledger Vouchers loaded, every ledger in both (1 with no net"
        if ok
        else "FY25: 1 trial balance ledgers are not in its Ledger Vouchers"
    )

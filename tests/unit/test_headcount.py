"""Headcount (SPEC-22 item 15): employees on roll at a snapshot date by the playbook's function,
attrition only when leavers can be told (else not derivable, with the reason), leavers found
against the snapshot of the period before, top earners as tokens with their share of CTC, and E840
without a payroll file."""

import shutil
from datetime import date
from pathlib import Path

import pytest

from fin.audit.errors import ReconCannotRun
from fin.audit.logger import Run
from fin.config import load_config
from fin.diligence import headcount
from fin.diligence.sources import ingest_source
from fin.playbook import Resolved
from tests.payroll_fixtures import EMPLOYEE_NAMES, write_payroll
from tests.request_fixtures import STUB, make_root, source, staff

FY25_END, STUB_END = date(2025, 3, 31), date(2025, 9, 30)
OLD = date(2020, 1, 1)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_root(tmp_path_factory.mktemp("template"))


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def collect(root: Path) -> dict:
    return headcount.collect(Run("test", {}, root), "acme")


def test_headcount_at_a_date_counts_who_had_not_resigned_by_then(root: Path) -> None:
    file_id = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, file_id, FY25_END, [
        ("A", OLD, None, 3000000), ("B", OLD, None, 2000000),
        ("C", OLD, date(2025, 1, 31), 1000000), ("E", OLD, date(2025, 5, 31), 900000),
    ])  # fmt: skip

    result = collect(root)
    counts = {(r["basis"], r["function"]): r["employees"] for r in result["headcount"]}
    [attrition] = result["attrition"]

    assert result["rule"].value == "department"
    assert counts == {("total", "all"): 3, ("department", "Technology"): 2,
                      ("department", "(not stated)"): 1}  # fmt: skip
    assert (attrition["leavers"], attrition["opening"], attrition["closing"]) == (1, 4, 3)
    assert float(attrition["attrition"]) == pytest.approx(0.285714)
    assert "attrition 28.6%" in headcount.format_headcount(result)


def test_no_leavers_and_no_earlier_snapshot_is_not_derivable(root: Path) -> None:
    file_id = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, file_id, FY25_END, [("A", OLD, None, 100), ("B", OLD, None, 200)])

    [attrition] = collect(root)["attrition"]

    assert (attrition["attrition"], attrition["leavers"]) == (None, None)
    assert attrition["reason"].startswith("not derivable: the snapshot lists no leaver")


def test_a_snapshot_with_nobody_on_roll_shows_zero(root: Path) -> None:
    file_id = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, file_id, FY25_END, [("A", OLD, date(2025, 1, 31), 100)])

    counts = {(r["basis"], r["function"]): r["employees"] for r in collect(root)["headcount"]}

    assert counts == {("total", "all"): 0}


def test_leavers_are_found_against_the_snapshot_before_the_period(root: Path) -> None:
    fy25 = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, fy25, FY25_END, [("A", OLD, None, 1), ("B", OLD, None, 1), ("C", OLD, None, 1)])
    stub = source(root, "payroll", STUB, "sep.xlsx")
    staff(root, stub, STUB_END, [
        ("A", OLD, None, 1), ("B", OLD, date(2025, 7, 31), 1), ("D", date(2025, 6, 1), None, 1),
    ])  # fmt: skip

    by_period = {r["period"]: r for r in collect(root)["attrition"]}
    later = by_period[STUB]

    assert (later["opening"], later["closing"], later["leavers"]) == (3, 2, 2)
    assert later["opening_basis"] == "the snapshot before the period"
    assert float(later["attrition"]) == pytest.approx(0.8)
    assert by_period["FY25"]["attrition"] is None


def test_top_earners_are_tokens_with_their_share_of_ctc(root: Path, tmp_path: Path) -> None:
    payroll = write_payroll(tmp_path / "payroll.xlsx")
    ingest_source(Run("ingest", {}, root), load_config(root), "acme", payroll, "payroll", None)

    result = collect(root)
    text = headcount.format_headcount(result)

    assert [r["rank"] for r in result["top_earners"]] == [1, 2, 3]
    assert all(r["employee"].startswith("EMP-") for r in result["top_earners"])
    assert sum(r["ctc_share"] for r in result["top_earners"]) == pytest.approx(1)
    assert not any(name in text for name in EMPLOYEE_NAMES)
    assert "(unit not confirmed)" in text


def test_a_blank_ctc_leaves_the_shares_not_derivable(root: Path) -> None:
    file_id = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, file_id, FY25_END, [("A", OLD, None, 500), ("B", OLD, None, None)])

    [top] = collect(root)["top_earners"]

    assert (top["ctc_share"], top["blank_ctc"]) == (None, 1)


def test_the_playbook_rule_names_the_function(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file_id = source(root, "payroll", "FY25", "fy25.xlsx")
    staff(root, file_id, FY25_END, [("A", OLD, None, 1)])
    chosen = Resolved("headcount_function", "vertical", "P-001", "playbook P-001")
    monkeypatch.setattr(headcount, "rule", lambda *_: chosen)

    bases = {r["basis"] for r in collect(root)["headcount"]}

    assert bases == {"total", "vertical"}


def test_no_payroll_file_is_e840(root: Path) -> None:
    with pytest.raises(ReconCannotRun, match="no payroll snapshot"):
        collect(root)

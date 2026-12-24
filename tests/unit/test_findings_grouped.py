"""Many findings of one kind on one file are one row, in the list and on the deal page, and one
decision (`fin.findings_grouped`)."""

import json
from pathlib import Path

import pytest

from fin.db.conn import connect
from fin.findings_grouped import GROUP, grouped
from fin.paths import company_db_path
from fin.services.ingest import ensure_company_db
from fin.view import presses, sync
from tests.helpers import fin, fin_output, rows


@pytest.fixture
def root(init_root: Path) -> Path:
    """Five rows left out of a day book, two of another kind on it, one on another file."""
    ensure_company_db(init_root, "acme")
    with connect(company_db_path(init_root, "acme"), write=True) as con:
        for file, kind, count in (
            ("day book.xlsx", "row_left_out", 5),
            ("day book.xlsx", "party_not_stated", 2),
            ("bank.xlsx", "row_left_out", 1),
        ):
            for n in range(count):
                con.execute(
                    "INSERT INTO findings (file_id, file_name, check_name, code, finding, message, "
                    "status, status_run_id, status_at, run_id, recorded_at) "
                    "VALUES (1, ?, 'not_read', 'E411', ?, ?, 'open', 'r', now(), 'r', now())",
                    [file, kind, f"line {n + 1} of {kind}"],
                )
    return init_root


def accepted(root: Path) -> list[tuple[str, int]]:
    return rows(
        root,
        "SELECT finding, count(*) FROM findings WHERE status = 'accepted' GROUP BY 1 ORDER BY 1",
    )


def test_many_of_one_kind_are_one_line_with_a_count_and_an_example(root: Path) -> None:
    shown = fin_output("findings", "list", "acme")

    assert "  #1-5: 5 row_left_out, e.g. " in shown
    assert "line 1 of row_left_out" in shown and "line 2 of row_left_out" not in shown
    assert "line 2 of row_left_out" in fin_output("findings", "list", "acme", "--full")
    short = json.loads(fin_output("findings", "list", "acme", "--json"))
    assert [(r["count"], r["ids"]) for r in short if "ids" in r] == [(5, "1-5")]
    each = fin_output("findings", "list", "acme", "--file", "day book.xlsx", "--kind",
                      "row_left_out", "--json")  # fmt: skip
    assert [r["finding_id"] for r in json.loads(each)] == [1, 2, 3, 4, 5]


def test_a_kind_on_a_file_is_accepted_in_one_go(root: Path) -> None:
    fin_output("findings", "accept", "acme", "--file", "day book.xlsx", "--kind", "row_left_out")
    assert accepted(root) == [("row_left_out", 5)]

    again = fin("findings", "accept", "acme", "--file", "day book.xlsx", "--kind", "row_left_out")
    assert "E406" in again.output
    assert fin("findings", "accept", "acme").exit_code == 2
    assert accepted(root) == [("row_left_out", 5)]
    fin_output("findings", "accept", "acme", "--file", "day book.xlsx")
    assert accepted(root) == [("party_not_stated", 2), ("row_left_out", 5)]


def test_a_press_on_the_pages_row_accepts_every_finding_it_stands_for(root: Path) -> None:
    folder = Path(sync.sync(root, "acme")["dir"])
    tabs = json.loads((folder / "deal.json").read_text(encoding="utf-8"))["tabs"]
    shown = [row for row, _ in presses.rows_of(tabs, "finding-accept").values()]
    assert len(shown) == 4
    row = next(r for r in shown if r["id"] == "1")

    fin_output("view", "apply", "acme", f"finding-accept:1@{presses.press_hash([row['hash']])}")

    assert accepted(root) == [("row_left_out", 5)]


def test_a_press_is_refused_when_a_finding_of_its_row_was_replaced(root: Path) -> None:
    folder = Path(sync.sync(root, "acme")["dir"])
    tabs = json.loads((folder / "deal.json").read_text(encoding="utf-8"))["tabs"]
    row = presses.rows_of(tabs, "finding-accept")["1"][0]
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE findings SET status = 'resolved' WHERE finding_id = 3")
        con.execute(
            "INSERT INTO findings (file_id, file_name, check_name, code, finding, message, status, "
            "status_run_id, status_at, run_id, recorded_at) SELECT file_id, file_name, check_name, "
            "code, finding, 'another line', 'open', 'r', now(), 'r', now() FROM findings "
            "WHERE finding_id = 3"
        )

    said = fin("view", "apply", "acme", f"finding-accept:1@{presses.press_hash([row['hash']])}")

    assert said.exit_code != 0 and "changed since it was pressed" in said.output
    assert accepted(root) == []


def test_two_companies_findings_are_not_one_row() -> None:
    one = [{**dict.fromkeys(GROUP), "company": "acme", "finding_id": n} for n in range(3)]
    assert len(grouped([*one, *({**r, "company": "beta"} for r in one)])) == 6


def test_a_difference_is_accepted_by_its_check_not_with_every_other_one(root: Path) -> None:
    with connect(company_db_path(root, "acme"), write=True) as con:
        for check in ["balance_sheet_tie"] * 4 + ["cross_document"]:
            con.execute(
                "INSERT INTO findings (file_id, file_name, check_name, code, finding, message, "
                "status, status_run_id, status_at, run_id, recorded_at) "
                "VALUES (1, 'fs.xlsx', ?, 'E401', 'differ', 'm', 'open', 'r', now(), 'r', now())",
                [check],
            )
    shown = fin_output("findings", "list", "acme")
    assert "  #9-12: 4 balance_sheet_tie, e.g. m\n" in shown
    assert "  #13 E401: m\n" in shown
    assert "to save as is: `fin findings accept <company> <ids>` (3 7 10-40)\n" in shown

    fin_output("findings", "accept", "acme", "--file", "fs.xlsx", "--kind", "balance_sheet_tie")

    assert rows(root, "SELECT DISTINCT check_name FROM findings WHERE status = 'accepted'") == [
        ("balance_sheet_tie",)
    ]

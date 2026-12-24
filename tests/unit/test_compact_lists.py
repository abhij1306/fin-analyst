"""What fin prints for a chat: query rows as a table, ids as ranges, and list items alike as one
line."""

from datetime import datetime
from decimal import Decimal
from typing import Any

import duckdb
import pytest
import typer

from fin.actor import CLAUDE, decided_by
from fin.audit.errors import FinError, InvalidMapping
from fin.cli.data import _limited
from fin.ids import RUNS, chosen, parse, spelled
from fin.map.review_lines import echo_items, echo_kind
from fin.output.table import number, table
from fin.query.plain_guide import describe_plain, format_plain
from fin.services.reviews import KINDS

Row = dict[str, Any]


def test_a_table_says_a_repeated_value_once_and_keeps_every_other() -> None:
    rows = [
        {"period": "FY25", "customer": f"Kite {n}", "paid": None, "value": Decimal(n) / 4}
        for n in range(1, 4)
    ]
    head, body, files = table(rows)
    assert head == ["every row: period FY25", "no value in any row: paid", "customer|value"]
    assert body == ["Kite 1|0.25", "Kite 2|0.5", "Kite 3|0.75"]
    assert files == []


def test_a_table_of_two_rows_keeps_its_columns() -> None:
    assert table([{"a": 1, "b": None}, {"a": 1, "b": None}]) == (["a|b"], ["1", "1"], [])
    assert table([]) == ([""], [], [])


def test_a_cut_table_says_of_every_row_only_what_the_rows_left_out_share() -> None:
    def row(n: int) -> Row:
        source = {"source_file": f"{n // 5}.pdf", "source_ref": "p. 1"}
        kept = {"scope": "standalone", "period": "FY25" if n < 5 else "FY24", "value": n}
        return kept | source | {"source_confirmed": True, "source_read_by": "fin"}

    _, lines = _limited({"row_count": 9, "rows": [row(n) for n in range(9)]}, 4)
    assert lines[0].startswith("showing 4 of 9: ")
    assert lines[1:4] == ["every row: scope standalone", "period|value|source", "FY25|0|[1] p. 1"]
    assert lines[7:] == ["[1] 0.pdf"]


def test_the_source_columns_are_one_cell_and_say_what_is_unusual() -> None:
    def row(ref: str, confirmed: bool, reader: str) -> Row:
        source = {"source_file": "ar.pdf", "source_ref": ref}
        return {"value": 1, **source, "source_confirmed": confirmed, "source_read_by": reader}

    head, body, files = table([row("PL!C5", True, "fin"), row("p. 4", False, "claude")])
    assert head == ["value|source"]
    assert body == ["1|[1] PL!C5", "1|[1] p. 4 unconfirmed read by claude"]
    assert files == ["[1] ar.pdf"]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Decimal("1200.500000"), "1200.5"),
        (Decimal("100"), "100"),
        (0.1 + 0.2, "0.3"),
        (Decimal("-0.0000004"), "-4e-7"),
        (0.0, "0"),
        (-0.0, "0"),
        (float("nan"), "nan"),
    ],
)
def test_a_number_has_no_trailing_zeros_and_never_reads_as_nil(value: Any, text: str) -> None:
    assert number(value) == text


def test_a_cell_stays_on_its_line_and_a_midnight_is_a_date() -> None:
    _, body, _ = table([{"a": "x|y\nz", "b": datetime(2025, 3, 31)}])
    assert body == ["x\\|y z|2025-03-31"]


def test_a_selected_source_column_and_a_last_pipe_are_kept() -> None:
    source = {"source_file": "ar.pdf", "source_ref": "p. 1"}
    row = {"source": "audited", **source, "source_confirmed": True, "source_read_by": "fin"}
    assert table([row])[:2] == (["source|source_cell"], ["audited|[1] p. 1"])
    assert table([{"a": "A|", "b": None, "c": None}])[1] == ["A\\|"]


def test_ranges_take_the_waiting_ids_in_them() -> None:
    ids = parse(["2", "5-9", "8"])
    assert chosen(ids, [1, 5, 8, 12], InvalidMapping) == [2, 5, 8]
    with pytest.raises(FinError, match="nothing in 20-30 waits"):
        chosen(parse(["20-30"]), [1, 5], InvalidMapping)


@pytest.mark.parametrize("text", ["x", "3-", "-3", "9-3", "1-2-3"])
def test_what_is_not_an_id_or_a_range_is_refused(text: str) -> None:
    with pytest.raises(typer.BadParameter):
        parse([text])


def test_ids_are_said_as_runs() -> None:
    assert spelled([3, 1, 2, 7]) == "1-3, 7"
    assert spelled(list(range(0, 2 * RUNS + 2, 2))).endswith(f"{2 * RUNS - 2}, ...")


def label(n: int, account: str | None, confidence: float | None = 0.9) -> Row:
    return {
        "id": n,
        "status": "proposed" if account else "pending",
        "statement": "balance_sheet",
        "section": "",
        "label": f"Label {n}",
        "facts": 1,
        "where": [],
        "account": account,
        "confidence": confidence,
        "reason": "by name" if account else None,
    }


def text(item: Row) -> str:
    return f"one {item['id']}"


def test_labels_with_one_proposal_are_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    items = [label(n, "trade_payables") for n in range(1, 9)]
    items += [label(9, "trade_payables", 0.6), label(10, None, None), label(11, None, None)]
    echo_items(items, text, False, False)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("#1-8 (8) [proposed] -> balance_sheet trade_payables (confidence")
    assert lines[0].endswith("'Label 5' and 3 more")
    assert "one 9" in lines
    assert any(line.startswith("#10-11 (2) [pending]") and "'Label 11'" in line for line in lines)

    echo_items(items, text, False, True)
    assert capsys.readouterr().out.splitlines()[:2] == ["one 1", "one 2"]


def test_net_debt_classes_with_one_reason_are_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    row = {"status": "proposed", "debt_class": "debt", "reason": "loan", "account": None}
    rows = [
        row | {"class_id": n, "ledger": f"Loan {n}", "default_class": None} for n in range(1, 4)
    ]
    echo_kind(rows, KINDS["netdebt"], False, False)
    [line] = capsys.readouterr().out.splitlines()
    assert line == "#1-3 (3) [proposed] -> debt: loan: 'Loan 1', 'Loan 2', 'Loan 3'"


def test_a_decision_claude_entered_is_the_users() -> None:
    assert decided_by(CLAUDE, True) == "the user (entered by Claude)"
    assert decided_by(CLAUDE, False) == decided_by(CLAUDE, None) == "Claude"


def test_plain_tables_with_the_same_columns_are_one_line_and_a_name_adds_a_sample() -> None:
    con = duckdb.connect()
    con.execute(
        """
        CREATE SCHEMA plain;
        CREATE TABLE table_files (file_id INTEGER, file_name VARCHAR);
        CREATE TABLE table_sheets (table_name VARCHAR, row_count INTEGER, file_id INTEGER,
            sheet VARCHAR);
        INSERT INTO table_files VALUES (1, 'stock.xlsx');
        INSERT INTO table_sheets VALUES ('stock_24', 1, 1, 'A'), ('stock_25', 1, 1, 'B');
        CREATE TABLE plain.stock_24 AS SELECT 1 AS source_row, 'Bolt' AS item, 'Raw' AS "group";
        CREATE TABLE plain.stock_25 AS SELECT 1 AS source_row, 'Nut' AS item, NULL AS "group";
        """
    )
    [_, line] = format_plain(describe_plain(con, "plain")).splitlines()
    assert line == 'stock_24 (1), stock_25 (1): item, "group"'
    [_, line] = format_plain(describe_plain(con, "plain.stock_24")).splitlines()
    assert line == 'stock_24 (1): item VARCHAR (Bolt), "group" VARCHAR (Raw)'
    [_, *lines] = format_plain(describe_plain(con, "plain.stock_")).splitlines()
    assert lines[1] == 'stock_25 (1): item VARCHAR (Nut), "group" "NULL" (no value)'
    assert format_plain(describe_plain(con, "plain.x")) == "no plain tables of that name"


def test_a_long_list_with_no_proposal_is_cut_and_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    echo_items([label(n, None) for n in range(500)], lambda _: "", json_output=False, full=False)
    out = capsys.readouterr().out
    assert "and 400 more (`--full`)" in out and "'Label 99'" in out and "'Label 100'" not in out

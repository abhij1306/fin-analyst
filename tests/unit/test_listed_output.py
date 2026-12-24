"""Long lists (`fin.output.listed`): what fits is printed, the output says how many there are, and
`--full` (`--limit 0` for `fin sql`) prints every one."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.audit.trace import latest
from fin.output import listed
from fin.output.listed import ROOM, brief, capped, echo_rows, fitting, slim
from fin.reconcile.base import largest, printed
from tests.helpers import execute, fin, plain
from tests.statements_fixtures import make_statements_root


def _row(n: int) -> dict[str, Any]:
    return {"id": n, "text": "x" * 90, "none": None}


def _line(row: dict[str, Any]) -> str:
    return f"#{row['id']} {row['text']}"


def test_fitting_keeps_at_least_one() -> None:
    assert fitting([]) == 0
    assert fitting(["x" * (ROOM * 2), "y"]) == 1
    assert fitting(["x" * 99] * 200) == ROOM // 100


def test_a_long_list_is_cut_and_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    rows = [_row(n) for n in range(500)]
    echo_rows(rows, False, _line, "none", full=False)
    text = capsys.readouterr().out
    assert len(text) < ROOM + 200
    shown = text.count("#")
    assert text.splitlines()[-1] == f"showing {shown} of 500: `--full` prints every one"

    echo_rows(rows, True, _line, "none", full=False)
    data = json.loads(capsys.readouterr().out)
    assert data["row_count"] == 500
    assert data["shown"] == len(data["rows"]) < 500
    assert data["rows"] == rows[: data["shown"]]

    echo_rows(rows, True, _line, "none", full=True)
    assert json.loads(capsys.readouterr().out) == rows


def test_a_short_list_is_whole(capsys: pytest.CaptureFixture[str]) -> None:
    echo_rows([_row(1)], True, _line, "none", full=False)
    assert json.loads(capsys.readouterr().out) == [_row(1)]
    echo_rows([], False, _line, "none", full=False)
    assert capsys.readouterr().out == "none\n"
    assert brief(["a", "b"], "rest") == ["a", "b"]
    assert "notes" not in capped({"a": [_row(1)]})


def test_several_lists_in_one_object_name_the_cut_one() -> None:
    data = capped({"a": [_row(1)], "b": [_row(n) for n in range(500)]})
    assert data["a"] == [_row(1)]
    assert list(data["notes"]) == ["b"]
    assert data["notes"]["b"].startswith(f"showing {len(data['b'])} of 500")


def test_slim_drops_missing_values_never_a_zero() -> None:
    row = {"a": None, "b": 0, "c": Decimal(0), "run_id": "r"}
    assert slim([row], "run_id") == [{"b": 0, "c": Decimal(0)}]


def _recon(n: int, difference: int, needs_query: bool = True) -> dict[str, Any]:
    return {"n": n, "difference": Decimal(difference), "amount_inr": None,
            "needs_query": needs_query, "query_id": None}  # fmt: skip


def test_a_reconciliation_shows_the_lines_that_wait_largest_first() -> None:
    lines = [_recon(1, 5), _recon(2, -900), _recon(3, 9999, needs_query=False), _recon(4, 70)]
    assert [x["n"] for x in largest(lines, 2)] == [2, 4]
    assert largest(lines, 4) == lines
    assert largest(lines, None) == lines
    text = printed(lines, lambda x: str(x["n"]), 2)
    assert text == ["2", "4", "  the first 2 of 4 lines, 3 of them need a query"]


def test_the_history_keeps_the_latest_and_counts_the_rest() -> None:
    problems = [{"level": "warning"}] * 6 + [{"level": "error"}]
    runs = [{"run_id": n, "problems": problems} for n in range(20)]
    kept = latest({"company": "acme", "runs": runs, "writes": [1, 2]})
    assert [r["run_id"] for r in kept["runs"]] == list(range(5, 20))
    assert kept["runs"][0]["more_problems"] == 2
    assert kept["runs"][0]["problems"][0] == {"level": "error"}
    assert kept["writes"] == [1, 2]
    assert kept["earlier"] == {"runs": 5}


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = make_statements_root(tmp_path)
    monkeypatch.setenv("FIN_DATA_DIR", str(root))
    return root


@pytest.mark.usefixtures("data")
def test_sql_prints_the_rows_that_fit_and_the_count_of_all() -> None:
    sql = "SELECT n, 'row ' || repeat('x', 90) || n AS text FROM unnest(range(250)) t(n)"

    def read(*args: str) -> dict[str, Any]:
        return json.loads(fin("sql", "acme", "--json", "--sql", sql, *args).stdout)

    cut = read()
    assert cut["row_count"] == 250
    assert len(cut["rows"]) < 250
    assert cut["note"].startswith(f"showing {len(cut['rows'])} of 250")
    text = fin("sql", "acme", "--sql", sql).stdout.splitlines()
    assert text[0] == cut["note"]
    assert len(text) == len(cut["rows"]) + 2
    assert len(read("--limit", "3")["rows"]) == 3
    whole = read("--limit", "0")
    assert len(whole["rows"]) == 250
    assert "note" not in whole
    refused = fin("sql", "acme", "--sql", "DELETE FROM facts", "--write", "--limit", "5")
    assert refused.exit_code == 2
    assert "--limit applies to a SELECT" in plain(refused.output)


def test_a_list_command_is_cut_unless_full(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    execute(
        data,
        "INSERT INTO findings (check_name, code, finding, message, status, run_id, "
        "recorded_at, status_run_id, status_at) "
        "SELECT 'c', 'E411', 'f' || i, 'finding ' || i, 'open', 'r0', now(), 'r0', now() "
        "FROM range(30) t(i)",
    )
    whole = json.loads(fin("findings", "list", "acme", "--json", "--full").stdout)
    assert len(whole) == 30
    monkeypatch.setattr(listed, "ROOM", 2_000)
    cut = json.loads(fin("findings", "list", "acme", "--json").stdout)
    assert cut["row_count"] == 30
    assert cut["shown"] == len(cut["rows"]) < 30

"""An FDD finding linked to a reconciliation carries the sum of the lines that need a query, and no
amount (not zero) when no line counts or one has no rupee amount (rule 1, fdd_finding_rows)."""

from pathlib import Path

from fin.db.conn import connect
from fin.db.schema import ensure_database


def finding_amount(
    tmp_path: Path, lines: list[tuple[bool, str | None, float, float | None]]
) -> object:
    path = tmp_path / "co.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO fdd_findings (engagement_id, area, title, observation, impact_type, "
            "severity, deal_consideration, evidence, recon_id, status, created_run_id, created_at, "
            "status_run_id, status_at) VALUES (1, 'revenue', 't', 'o', 'revenue', 'high', 'price', "
            "'e', 7, 'draft', 'r', now(), 'r', now())"
        )
        for no, (needs_query, currency, difference, amount_inr) in enumerate(lines, start=1):
            con.execute(
                "INSERT INTO recon_items (recon_id, item_no, kind, needs_query, currency, "
                "difference, amount_inr) VALUES (7, ?, 'difference', ?, ?, ?, ?)",
                [no, needs_query, currency, difference, amount_inr],
            )
    with connect(path) as con:
        return con.execute("SELECT amount FROM fdd_finding_rows").fetchone()[0]


def test_the_amount_is_the_sum_of_the_lines_that_need_a_query(tmp_path: Path) -> None:
    lines = [(True, None, -150000.0, None), (True, "INR", 50000.0, None), (False, None, 9.0, None)]

    assert finding_amount(tmp_path, lines) == 200000


def test_no_line_needing_a_query_is_no_amount_not_zero(tmp_path: Path) -> None:
    assert finding_amount(tmp_path, [(False, None, -7200000.0, None)]) is None


def test_a_foreign_line_with_no_rupee_amount_leaves_the_amount_unknown(tmp_path: Path) -> None:
    lines = [(True, None, -150000.0, None), (True, "USD", -1000.0, None)]

    assert finding_amount(tmp_path, lines) is None

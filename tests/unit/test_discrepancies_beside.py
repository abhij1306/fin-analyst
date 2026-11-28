"""The reconciliations off the headline-to-invoice ladder (cut-off, GST, bank against the trial
balance, ...) are rows of `discrepancies` too, as roots: listed with their sides, never under a
headline row nor counted in what it explains."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.discrepancies.view import add_view

RUNS = (
    (1, "tb_vs_statements"),
    (2, "sales_cutoff"),
    (3, "gstr3b_vs_books"),
    (4, "bank_vs_tb"),
)
LINES = (
    (1, None, "revenue", "difference", "revenue", -300000, False),
    (2, "invoice", "INV-9 billed ahead", "left_only", "revenue", 7200000, True),
    (2, "coverage", "register end", "not_reconciled", None, None, False),
    (3, "gst", "2024-09 output_tax", "difference", None, 1296000, True),
    (4, "balance", "cash and bank", "difference", None, -1180000, True),
)


def rows(tmp_path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    path = tmp_path / "co.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (engagement_id, periods, query_threshold, status, "
            "opened_run_id, opened_at) VALUES (1, 'FY25', 100000, 'open', 'r', now())"
        )
        for recon_id, name in RUNS:
            con.execute(
                "INSERT INTO recon_runs (recon_id, engagement_id, name, period, scope, "
                "left_file_id, threshold, input_hash, unmapped, run_id, created_at) "
                "VALUES (?, 1, ?, 'FY25', 'standalone', 1, 100000, 'h', 0, 'r', now())",
                [recon_id, name],
            )
        for no, (recon_id, level, key, kind, account, difference, needs) in enumerate(LINES):
            con.execute(
                "INSERT INTO recon_items (recon_id, item_no, kind, level, key, account, "
                "left_amount, difference, needs_query) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [recon_id, no, kind, level, key, account, difference, difference, needs],
            )
    with connect(path) as con:
        con.execute(
            "CREATE TEMP TABLE statement_paths (ancestor VARCHAR, descendant VARCHAR, "
            "sign INTEGER, between VARCHAR[], either_sign BOOLEAN)"
        )
        add_view(con)
        found = fetch_dicts(con, "SELECT * FROM discrepancies")
    return {(r["reconciliation"], r["key"]): r for r in found}


def test_lines_off_the_ladder_are_roots_with_their_own_sides(tmp_path: Path) -> None:
    found = rows(tmp_path)

    assert {k: (r["level"], r["parent_id"], r["difference"]) for k, r in found.items()} == {
        ("tb_vs_statements", "revenue"): ("headline", None, Decimal("-300000.00")),
        ("sales_cutoff", "INV-9 billed ahead"): ("transaction", None, Decimal("7200000.00")),
        ("gstr3b_vs_books", "2024-09 output_tax"): ("account", None, Decimal("1296000.00")),
        ("bank_vs_tb", "cash and bank"): ("account", None, Decimal("-1180000.00")),
    }
    cutoff = found[("sales_cutoff", "INV-9 billed ahead")]
    assert (cutoff["left_name"], cutoff["right_name"], cutoff["queryable"]) == (
        "register",
        "not compared",
        True,
    )


def test_a_root_beside_the_ladder_explains_no_headline(tmp_path: Path) -> None:
    revenue = rows(tmp_path)[("tb_vs_statements", "revenue")]

    assert (revenue["children"], revenue["explained"], revenue["unexplained"]) == (
        0,
        Decimal("0.00"),
        Decimal("-300000.00"),
    )

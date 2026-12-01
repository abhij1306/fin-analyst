"""SPEC-22 item 12 (owner decision 14): every adjustment is labelled investor, seller or both, and
adjusted EBITDA and the bridge give one total per view. Figures from tests/diligence_ui_fixtures.py
(FY25 reported EBITDA 15,00,000)."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.actor import USER
from fin.audit.errors import AdjustmentInvalid
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.db.rows import fetch_dicts
from fin.diligence import adjustments
from fin.paths import company_db_path
from fin.services import diligence as services
from tests.diligence_ui_fixtures import HEADER, ROWS, build_root, write_walk


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = build_root(tmp_path)
    opened = services.open_engagement(root, "acme", services.Terms(["FY25"]), via="cli", actor=USER)
    assert opened.ok, opened.lines
    return root


def propose(root: Path, view: str, amount: int) -> dict[str, Any]:
    return adjustments.propose(
        Run("adjust propose", {}, root), "acme", period="FY25", scope="standalone",
        category="normalisation", view=view, description=f"{view} item", amount=Decimal(amount),
        evidence=adjustments.Evidence(source_ref="Notes p. 3"),
    )  # fmt: skip


def query(root: Path, sql: str) -> list[dict[str, Any]]:
    with connect(company_db_path(root, "acme")) as con:
        return fetch_dicts(con, sql)


def test_both_totals_take_the_both_adjustments_and_their_own_view(root: Path) -> None:
    for view, amount in (("both", 100000), ("investor", 50000), ("seller", -20000)):
        propose(root, view, amount)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE adjustments SET status = 'accepted'")

    [row] = query(root, "SELECT * FROM adjusted_ebitda WHERE scope = 'standalone'")
    assert (row["reported_ebitda"], row["adjusted_ebitda"]) == (Decimal(1500000), Decimal(1600000))
    assert (row["investor_ebitda"], row["seller_ebitda"]) == (Decimal(1650000), Decimal(1580000))
    assert (row["investor_adjustments"], row["seller_adjustments"]) == (
        Decimal(150000),
        Decimal(80000),
    )
    steps = query(
        root,
        "SELECT kind, view, amount FROM ebitda_bridge WHERE scope = 'standalone' ORDER BY step",
    )
    assert [(s["kind"], s["view"], s["amount"]) for s in steps] == [
        ("reported", None, Decimal(1500000)),
        ("adjustment", "both", Decimal(100000)),
        ("both", "both", Decimal(1600000)),
        ("adjustment", "investor", Decimal(50000)),
        ("investor", "investor", Decimal(1650000)),
        ("adjustment", "seller", Decimal(-20000)),
        ("seller", "seller", Decimal(1580000)),
    ]


def test_an_adjustment_in_one_view_only_moves_that_total(root: Path) -> None:
    propose(root, "investor", 50000)
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute("UPDATE adjustments SET status = 'accepted'")

    [row] = query(root, "SELECT * FROM adjusted_ebitda WHERE scope = 'standalone'")
    assert row["adjusted_ebitda"] == row["seller_ebitda"] == Decimal(1500000)
    assert row["investor_ebitda"] == Decimal(1550000)


def test_a_view_outside_the_three_is_e804(root: Path) -> None:
    with pytest.raises(AdjustmentInvalid, match="labelled investor, seller or both, not 'buyer'"):
        propose(root, "buyer", 1)
    assert query(root, "SELECT * FROM adjustments") == []


def test_the_walk_sheet_view_column_is_required_and_kept(root: Path, tmp_path: Path) -> None:
    without = [r[:-1] for r in ROWS]
    walk = write_walk(tmp_path / "no-view.xlsx", [HEADER[:-1], *without])
    refused = services.import_adjustments(root, "acme", walk, None, via="cli", actor=USER)
    assert (refused.ok, refused.code) == (False, "E847")
    assert "view" in refused.lines[-1], refused.lines

    walk = write_walk(tmp_path / "walk.xlsx", [ROWS[0], [*ROWS[1][:-1], "Investor"]])
    imported = services.import_adjustments(root, "acme", walk, None, via="cli", actor=USER)
    assert imported.ok, imported.lines
    views = query(root, "SELECT view FROM adjustments ORDER BY adj_id")
    assert [v["view"] for v in views] == ["both", "investor"]

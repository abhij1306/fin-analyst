"""Second-round diligence fixes from the 2026-11-29 test run: open items replace
gate G4 (owner decision 1, 2026-11-30), the reconciliation sides in the query export (DI-3), the
evidence status of an accepted adjustment (DI-4), the report hint (DI-5), a net working capital
reference without a component (DI-6), and E840 in a new engagement (DI-8). Synthetic rows only."""

import shutil
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import DuplicateFile, ReconCannotRun
from fin.audit.logger import Run
from fin.config import Display
from fin.dataroom.load import waiting
from fin.dataroom.scan import plan_of
from fin.db.conn import connect
from fin.diligence import engagement, gates
from fin.diligence.loading import refuse_duplicate
from fin.paths import company_db_path
from fin.reconcile import NAMES, run_all
from fin.reconcile.format import LEFT
from fin.report import dd_render
from fin.report.dd_tables import adjustments_table
from fin.report.kinds import make
from tests.engagement_root import engagement_root

UNIT = Display("rupees", 2, "minus", "Rs")


def run(root: Path) -> Run:
    return Run("test", {}, root)


def sql(root: Path, text: str, args: list[Any] | None = None) -> list[tuple[Any, ...]]:
    with connect(company_db_path(root, "acme"), write=True) as con:
        return con.execute(text, args or []).fetchall()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return engagement_root(tmp_path_factory.mktemp("template"))


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "data"))


def add_adjustment(root: Path, status: str, query_status: str) -> int:
    [(query_id,)] = sql(
        root,
        "INSERT INTO accountant_queries (engagement_id, origin, question, sources, status, "
        "created_run_id, created_at, status_run_id, status_at) VALUES (1, 'manual', 'Why?', "
        "'a.xlsx PL!C7', ?, 'r0', now(), 'r0', now()) RETURNING query_id",
        [query_status],
    )
    [(adj_id,)] = sql(
        root,
        "INSERT INTO adjustments (engagement_id, period, scope, category, view, amount, "
        "revenue_effect, "
        "cost_effect, description, query_id, status, created_run_id, created_at, status_run_id, "
        "status_at) VALUES (1, 'FY25', 'standalone', 'normalisation', 'both', 10, 0, -10, "
        "'one-off', ?, "
        "?, 'r0', now(), 'r0', now()) RETURNING adj_id",
        [query_id, status],
    )
    return int(adj_id)


def test_engagement_status_lists_the_open_items_and_none_when_nothing_waits(root: Path) -> None:
    empty = engagement.format_status(engagement.engagement_status(run(root), "acme"))
    proposed = add_adjustment(root, "proposed", "sent")
    withdrawn = add_adjustment(root, "accepted", "withdrawn")

    result = engagement.engagement_status(run(root), "acme")
    text = engagement.format_status(result)

    assert "  open items: none" in empty.splitlines()
    assert [line.split(" (")[0] for line in result["open_items"]] == [
        f"proposed adjustments: #{proposed}",
        f"accepted adjustments whose evidence is withdrawn: #{withdrawn}",
    ]
    assert "  open items (they never block a command):" in text.splitlines()
    assert f"    - {result['open_items'][1]}" in text.splitlines()


def test_open_items_never_stop_the_close_once_g3_is_approved(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_adjustment(root, "proposed", "sent")
    asked: list[str] = []
    monkeypatch.setattr(gates, "require", lambda ctx, gate, command: asked.append(gate))

    closed = engagement.close_engagement(run(root), "acme")

    assert closed["status"] == "closed"
    assert asked == ["G3"]


def test_every_reconciliation_names_both_sides_for_the_query_export() -> None:
    """DI-3: the export's Compared cell reads "<first> vs <second>", never "first vs second"."""
    missing = [name for name in (*NAMES, "service_recast") if name not in LEFT]

    assert missing == []
    assert LEFT["bank_vs_invoices"][0] == "bank receipts"


def test_the_adjustments_table_shows_the_evidence_status() -> None:
    """DI-4: an accepted adjustment whose query was withdrawn says so; a proposed one is blank."""
    base = {"period": "FY25", "category": "normalisation", "view": "both",
            "revenue_effect": Decimal(0), "cost_effect": Decimal(-10), "amount": Decimal(10),
            "description": "one-off", "query_id": 3, "finding_id": None,
            "source_ref": None}  # fmt: skip
    data = {
        "adjustments": [
            base | {"adj_id": 1, "status": "accepted", "evidence_status": "withdrawn"},
            base | {"adj_id": 2, "status": "accepted", "evidence_status": "live"},
            base | {"adj_id": 3, "status": "proposed", "evidence_status": None},
        ]
    }

    html = adjustments_table(data, UNIT)

    assert "Evidence status" in html
    assert "withdrawn" in html
    assert "live" in html


def test_the_stub_hint_repeats_the_options_given(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DI-5: `fin report <co> --fdd --drafts` tells the user to run it again with --drafts."""
    kind = replace(
        dd_render.DILIGENCE,
        option="--fdd",
        collect=lambda root, company, scope, narrative, **options: {"periods_shown": ["FY25"]},
    )

    result = make(run(root), "acme", None, False, kind, drafts=True)

    assert result["status"] == "stub_written"
    assert "`uv run fin report acme --fdd --drafts` again" in result["next"]


def test_a_net_working_capital_reference_carries_its_missing_components() -> None:
    """DI-6: the narrative value says what it is without, as the table does."""
    data = {
        "periods_shown": ["FY25"],
        "figures": {"net_working_capital": {"FY25": Decimal("500.00")}},
        "figure_notes": {"net_working_capital": {"FY25": "without inventories: no ledger"}},
    }

    text, _ = dd_render.substitute("NWC {{figure:net_working_capital:FY25}}.", data, UNIT)

    assert text == "NWC 500.00 Rs (without inventories: no ledger)."


def add_source_file(root: Path, engagement_id: int, sha: str) -> None:
    sql(
        root,
        "INSERT INTO source_files (engagement_id, kind, file_name, sha256, archive_path, period, "
        "period_start, period_end, basis, profile, status, run_id, ingested_at) VALUES (?, "
        "'bank', 'b.xlsx', ?, 'x', 'FY25', DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', "
        "'loaded', 'r0', now())",
        [engagement_id, sha],
    )


def second_engagement(root: Path) -> None:
    sql(root, "UPDATE engagement SET status = 'closed', closed_run_id = 'r1', closed_at = now()")
    sql(
        root,
        "INSERT INTO engagement (periods, query_threshold, status, opened_run_id, opened_at) "
        "VALUES ('FY25', 100000, 'open', 'r2', now())",
    )


def test_a_new_engagement_is_told_its_source_files_stay_with_the_earlier_one(root: Path) -> None:
    """DI-8: E840 names the cause (source files belong to their engagement) and the way forward."""
    add_source_file(root, 1, "sha-b")
    second_engagement(root)

    fin_run = run(root)
    with pytest.raises(ReconCannotRun) as refused:
        run_all(fin_run, "acme", None)

    message = str(refused.value)
    assert refused.value.code == "E840"
    assert "engagement #2 has no source files loaded" in message
    assert "do not carry over to a new one: 1 are loaded in engagement #1" in message
    assert "Ledger mappings are the company's and carry over" in message
    assert "`fin ingest acme <file> --kind <kind>`" in message


def test_the_same_file_loads_again_in_a_new_engagement_but_not_twice_in_one(root: Path) -> None:
    add_source_file(root, 1, "sha-b")
    second_engagement(root)

    with connect(company_db_path(root, "acme")) as con:
        refuse_duplicate(con, {"engagement_id": 2}, "b.xlsx", "sha-b")
        with pytest.raises(DuplicateFile, match="already loaded as source file_id"):
            refuse_duplicate(con, {"engagement_id": 1}, "b.xlsx", "sha-b")


def test_a_data_room_source_file_of_a_closed_engagement_waits_to_load_into_the_new_one(
    root: Path,
) -> None:
    """DI-8 on the Files screen: the data-room row loaded into engagement #1 is planned again once
    engagement #2 is open, so the next load puts it into #2; while #1 is open it stays loaded."""
    add_source_file(root, 1, "sha-b")
    sql(
        root,
        "INSERT INTO dataroom_files (sha256, folder, path, location, kind, duplicates, approved, "
        "status, run_id, scanned_at) VALUES ('sha-b', 'room', 'b.xlsx', 'b.xlsx', 'bank', [], "
        "true, 'loaded', 'r', now())",
    )

    def plan() -> tuple[str, str | None, list[str]]:
        with connect(company_db_path(root, "acme")) as con:
            [row] = plan_of(con)
        return row.status, row.loaded_as, [r.path for r in waiting([row])]

    status, loaded_as, todo = plan()
    assert (status, todo) == ("loaded", [])
    assert loaded_as is not None
    assert loaded_as.startswith("source file_id")
    second_engagement(root)
    assert plan() == ("planned", None, ["b.xlsx"])

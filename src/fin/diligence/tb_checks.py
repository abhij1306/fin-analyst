"""Gate G1 Ingestion's trial balance checks (docs/product.md, "Diligence rules and concepts"), used
by `fin.diligence.gates`.

They apply once the engagement has a stub or a loaded diligence source file; an engagement on
statements only says so in one passing line. Then, for every annual period and the stub:

- a loaded trial balance and Ledger Vouchers, and every trial balance ledger in the Ledger
  Vouchers (a ledger block, even one with no voucher lines in the year), but for one whose opening
  in the trial balance equals its closing: it did not move, so it needs no voucher;
- a file the user says the company does not have (`fin.diligence.unavailable`) passes, with their
  words, and is not compared;
- every trial balance ledger confirmed to an account (`fin map ledgers`, then the user confirms);
- each annual period's trial balance reconciled to its statements on the current data
  (`fin.reconcile.tb_vs_statements`: its latest run's input hash equals `fin.reconcile.now`), with
  every line at or above the threshold in a query;
- the stub is marked unaudited: it has no audited statement, so it is checked against its Ledger
  Vouchers only.

The inputs (source files with the files not available, ledger mappings, the latest reconciliation
per period) go into G1's hash, so a new file, a file recorded as not available or withdrawn, a
mapping change or a new reconciliation reopens it.
"""

from typing import Any

import duckdb

from fin.diligence.stub import UNAUDITED
from fin.diligence.unavailable import TITLES, Gap, in_force
from fin.playbook import values
from fin.reconcile import now, store
from fin.reconcile import tb_vs_statements as tb
from fin.wording import books_not_loaded, ledgers_not_mapped, map_then_reconcile, reconcile_again

Line = tuple[bool, str]


def _files(con: duckdb.DuckDBPyConnection, engagement_id: int) -> dict[tuple[str, str], int]:
    return {
        (kind, period): file_id
        for file_id, kind, period in con.execute(
            "SELECT file_id, kind, period FROM source_files WHERE engagement_id = ? "
            "AND status = 'loaded' AND kind IN ('trial_balance', 'ledger_vouchers')",
            [engagement_id],
        ).fetchall()
    }


def _missing_from_vouchers(
    con: duckdb.DuckDBPyConnection, tb: int, lv: int
) -> tuple[list[str], int]:
    """(the trial balance ledgers with no ledger block that moved or whose opening is not filed,
    how many others did not move)."""
    rows = con.execute(
        "SELECT ledger, count(*) = count(opening_debit - opening_credit) "
        "AND sum(opening_debit - opening_credit) = sum(closing_debit - closing_credit) "
        "FROM trial_balance WHERE file_id = ? AND row_type = 'ledger' "
        "AND ledger NOT IN (SELECT ledger FROM ledger_blocks WHERE file_id = ?) "
        'GROUP BY ledger ORDER BY min(sheet), min("row")',
        [tb, lv],
    ).fetchall()
    missing = [ledger for ledger, still in rows if not still]
    return missing, len(rows) - len(missing)


def _names(items: list[str]) -> str:
    return ", ".join(items[:5]) + (f" and {len(items) - 5} more" if len(items) > 5 else "")


def _period_lines(
    con: duckdb.DuckDBPyConnection,
    company: str,
    period: str,
    files: dict[tuple[str, str], int],
    gaps: list[Gap],
) -> list[Line]:
    tb, lv = files.get(("trial_balance", period)), files.get(("ledger_vouchers", period))
    known = {gap.kind: gap.text for gap in gaps if gap.period == period}
    absent = [
        title for kind, title in TITLES.items() if (kind, period) not in files and kind not in known
    ]
    lines: list[Line] = [(True, text) for text in known.values()]
    if absent:
        said = f"{period}: no loaded {' or '.join(absent)}"
        lines.append((False, books_not_loaded(said, company)))
    if tb is None or lv is None:
        return lines
    missing, still = _missing_from_vouchers(con, tb, lv)
    if missing:
        return [
            (
                False,
                f"{period}: {len(missing)} trial balance ledgers are not in its Ledger Vouchers "
                f"(ask for the export with all ledgers): {_names(missing)}",
            )
        ]
    note = f" ({still} with no net movement have no vouchers)" if still else ""
    said = f"{period}: trial balance and Ledger Vouchers loaded, every ledger in both{note}"
    return [(True, said)]


def _recon_line(ctx: Any, period: str) -> Line:
    con, company = ctx.con, ctx.company
    latest = store.latest_run(con, ctx.engagement["engagement_id"], tb.NAME, period)
    if latest is None or latest[1] != now(con, company, ctx.engagement, tb.NAME, period)[0]:
        state = "has not run" if latest is None else "ran on data that has changed since"
        said = f"{period}: {tb.NAME} {state}"
        return (False, reconcile_again(said, f"fin reconcile {company} --period {period}"))
    open_lines = con.execute(
        "SELECT count(*) FROM recon_items WHERE recon_id = ? AND kind NOT IN ('matched', "
        "'unmapped') AND abs(difference) >= ? AND (query_id IS NULL "
        "OR query_id IN (SELECT query_id FROM accountant_queries WHERE status = 'withdrawn'))",
        [latest[0], values.query_threshold(con)],
    ).fetchone()
    assert open_lines is not None
    if open_lines[0]:
        said = (
            f"{period}: {open_lines[0]} trial balance differences at or above the threshold are "
            "not in a query"
        )
        return (False, map_then_reconcile(said, company, period))
    return (
        True,
        f"{period}: trial balance reconciled to the statements; every difference at or above "
        "the threshold is in a query",
    )


def _stub_text(stub: str, gone: bool) -> str:
    if gone:
        return f"{stub}: {UNAUDITED}; not checked: a file is not available, no audited statement"
    return f"{stub}: {UNAUDITED}; checked against its Ledger Vouchers only (no audited statement)"


def checklist(ctx: Any) -> list[Line]:
    """The trial balance lines of G1's checklist (`ctx`: a `fin.diligence.gates.Context`)."""
    con, engagement = ctx.con, ctx.engagement
    files = _files(con, engagement["engagement_id"])
    stub, gaps = engagement.get("stub"), in_force(con, engagement["engagement_id"])
    if not files and not stub:
        return [
            (
                True,
                "no trial balance loaded and no stub: the trial balance checks apply once one is",
            ),
            *((True, gap.text) for gap in gaps),
        ]
    annual = engagement["periods"].split(",")
    lines: list[Line] = []
    for period in [*annual, *([stub] if stub else [])]:
        lines += _period_lines(con, ctx.company, period, files, gaps)
    unmapped = [
        ledger
        for (ledger,) in con.execute(
            "SELECT DISTINCT t.ledger FROM trial_balance t JOIN source_files s USING (file_id) "
            "WHERE s.status = 'loaded' AND s.engagement_id = ? AND t.row_type = 'ledger' "
            "AND t.ledger NOT IN (SELECT ledger FROM ledger_accounts WHERE status = 'confirmed') "
            "ORDER BY t.ledger",
            [engagement["engagement_id"]],
        ).fetchall()
    ]
    if unmapped:
        lines.append((False, ledgers_not_mapped(len(unmapped), ctx.company, _names(unmapped))))
    elif any(kind == "trial_balance" for kind, _ in files):
        lines.append((True, "every trial balance ledger is mapped to an account"))
    for period in annual:
        if ("trial_balance", period) in files:
            lines.append(_recon_line(ctx, period))
    if stub:
        gone = any(gap.period == stub for gap in gaps)
        lines.append((True, _stub_text(stub, gone)))
    return lines


def inputs(ctx: Any) -> dict[str, Any]:
    """G1's trial balance inputs: the source files and the files not available, the
    ledger mappings and the latest reconciliation of each annual period."""
    con, engagement_id = ctx.con, ctx.engagement["engagement_id"]
    runs = []
    for period in ctx.engagement["periods"].split(","):
        latest = store.latest_run(con, engagement_id, tb.NAME, period)
        if latest is not None:
            items = con.execute(
                "SELECT item_no, kind, account, ledger, difference, query_id, "
                "coalesce((SELECT status = 'withdrawn' FROM accountant_queries q "
                "WHERE q.query_id = i.query_id), false) FROM recon_items i "
                "WHERE recon_id = ? ORDER BY item_no",
                [latest[0]],
            ).fetchall()
            runs.append([period, latest[1], [list(item) for item in items]])
    return {
        "source files": [
            list(row)
            for row in con.execute(
                "SELECT file_id, kind, period, sha256, status FROM source_files "
                "WHERE engagement_id = ? ORDER BY file_id",
                [engagement_id],
            ).fetchall()
        ]
        + [
            ["not available", gap.kind, gap.period, gap.words, gap.run_id]
            for gap in in_force(con, engagement_id)
        ],
        "ledger mappings": [
            list(row)
            for row in con.execute(
                "SELECT ledger, account, status FROM ledger_accounts ORDER BY ledger"
            ).fetchall()
        ],
        "reconciliations": runs,
    }

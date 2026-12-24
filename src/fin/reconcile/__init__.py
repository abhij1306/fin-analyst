"""The reconciliations (docs/product.md D2 and D4): one function per reconciliation.

tb_vs_statements (`tb_vs_statements.py`), sales_register_vs_gl and purchase_register_vs_gl
(`registers.py`), gl_vs_tb (`gl_vs_tb.py`), payroll_vs_gl (`payroll_vs_gl.py`), F3's sales_cutoff
and purchase_cutoff (`cutoff.py`), F6's GST reconciliations (`gst.py`) and F7's
orderbook_vs_register (`orderbook_vs_register.py`, docs/product.md), the bank lines against the
bank ledger (`bank_ledger.py`), the closing balances against the trial balance (`bank_tb.py`) and
the registers against the reported figures (`reported.py`) compute lines from the loaded source
rows; `store.py` records a run; `items.py` raises one accountant query from many lines (`fin query
raise --items`); `checks.py` is gate G2's reconciliation checks. tb_vs_statements drafts its own
queries (`tb_queries.py` saves its runs) and is gate G1's (`fin.diligence.tb_checks`). It,
bank_vs_invoices (`bank.py`: a list to read),
SPEC-20's purchase_register_vs_gstr2b (`gstr2b.py`) and SPEC-22's sales_vs_purchases
(`sales_purchases.py`) are not required by G2 (`NOT_GATED`), nor is a confirmed saved compare
check, which runs as `check:<name>` (`saved_checks`, SPEC-23 row 5).
Each is deterministic SQL and grouping; none changes company data to make a line tie.
"""

import json
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import duckdb

from fin import wording
from fin.audit.errors import ReconCannotRun, ReconNotPossible, SavedCheckFailed, SavedCheckUnknown
from fin.audit.logger import Run
from fin.db.conn import remembered, transaction
from fin.diligence.engagement import company_database, require_open
from fin.disclosures import rpt
from fin.playbook import values
from fin.reconcile import (
    bank,
    bank_ledger,
    bank_tb,
    cutoff,
    gst,
    gstr2b,
    orderbook_vs_register,
    recast,
    registers,
    reported,
    sales_purchases,
    store,
    tb_queries,
)
from fin.reconcile import gl_vs_tb as gl_module
from fin.reconcile import payroll_vs_gl as payroll_module
from fin.reconcile import tb_vs_statements as tb
from fin.reconcile import walkthrough as walkthrough_module
from fin.reconcile.base import Computed, input_hash
from fin.reconcile.format import headline

Compute = Callable[[duckdb.DuckDBPyConnection, str, dict[str, Any], str], Computed]
Applies = Callable[[duckdb.DuckDBPyConnection, dict[str, Any], str], bool]

RECONCILIATIONS: dict[str, tuple[Compute, Applies]] = {
    tb.NAME: (tb.compute, tb.applies),
    registers.SALES.name: (
        registers.sales_register_vs_gl,
        lambda con, e, p: registers.applies(con, e, p, registers.SALES),
    ),
    registers.PURCHASE.name: (
        registers.purchase_register_vs_gl,
        lambda con, e, p: registers.applies(con, e, p, registers.PURCHASE),
    ),
    gl_module.NAME: (gl_module.gl_vs_tb, gl_module.applies),
    payroll_module.NAME: (payroll_module.payroll_vs_gl, payroll_module.applies),
    bank.INVOICES: (bank.bank_vs_invoices, bank.applies_invoices),
    bank_tb.NAME: (bank_tb.bank_vs_tb, bank_tb.applies),
    bank_ledger.NAME: (bank_ledger.bank_vs_ledger, bank_ledger.applies),
    **{
        spec.name: (partial(reported.compute, spec=spec), partial(reported.applies, spec=spec))
        for spec in reported.SPECS
    },
    walkthrough_module.NAME: (walkthrough_module.compute, walkthrough_module.applies),
    cutoff.SALES: (cutoff.sales_cutoff, cutoff.applies_sales),
    cutoff.PURCHASE: (cutoff.purchase_cutoff, cutoff.applies_purchase),
    orderbook_vs_register.NAME: (
        orderbook_vs_register.orderbook_vs_register,
        orderbook_vs_register.applies,
    ),
    gst.GSTR1_VS_SALES: (gst.gstr1_vs_sales_register, gst.applies_sales),
    gst.GSTR3B_VS_GSTR1: (gst.gstr3b_vs_gstr1, gst.applies_returns),
    gst.GSTR3B_VS_BOOKS: (gst.gstr3b_vs_books, gst.applies_books),
    gst.RCM: (gst.rcm, gst.applies_rcm),
    rpt.NAME: (rpt.rpt_vs_books, rpt.applies),
    gstr2b.NAME: (gstr2b.compute, gstr2b.applies),
    sales_purchases.NAME: (sales_purchases.compute, sales_purchases.applies),
}
NAMES = tuple(RECONCILIATIONS)
CHECK_PREFIX = "check:"
NOT_GATED = (tb.NAME, bank.INVOICES, gstr2b.NAME, sales_purchases.NAME)


def _key(engagement: dict[str, Any], *parts: str) -> tuple[str, ...]:
    return (*parts, json.dumps(engagement, sort_keys=True, default=str))


def applies(
    con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], name: str, period: str
) -> bool:
    """Whether the reconciliation's inputs for the period are loaded, worked out once per state of
    the company database (`fin.db.conn.remembered`)."""
    check = RECONCILIATIONS[name][1]
    key = _key(engagement, "applies", name, period)
    return remembered(con, key, lambda: check(con, engagement, period))


def now(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], name: str, period: str
) -> tuple[str | None, ReconCannotRun | ReconNotPossible | None]:
    """(the hash of what the reconciliation compares now, None) or (None, the E840 or E812 it
    cannot run with), computed once per state of the company database
    (`fin.db.conn.remembered`): the gates, the plan and `fin discrepancies` read it without running
    the reconciliation again."""

    def compute() -> tuple[str | None, ReconCannotRun | ReconNotPossible | None]:
        try:
            computed = RECONCILIATIONS[name][0](con, company, engagement, period)
        except (ReconCannotRun, ReconNotPossible) as error:
            return None, error
        return input_hash(computed, values.query_threshold(con)), None

    key = _key(engagement, "now", company, name, period)
    return remembered(con, key, compute)


def current_hash(
    con: duckdb.DuckDBPyConnection,
    root: Path | None,
    company: str,
    engagement: dict[str, Any],
    name: str,
    period: str,
) -> str | None:
    """The hash of what the reconciliation compares now (None when it cannot run now). `root` is
    the data folder, whose playbook gives the recast its revenue timing rule."""
    if name == recast.NAME:
        return recast.current_hash(con, root, company, engagement, period)
    if name.startswith(CHECK_PREFIX):
        from fin.reconcile import saved_checks

        return saved_checks.current_hash(con, root, name, period)
    return now(con, company, engagement, name, period)[0]


def periods_of(engagement: dict[str, Any]) -> list[str]:
    """The annual periods of the engagement, then its stub."""
    return [
        *engagement["periods"].split(","),
        *([engagement["stub"]] if engagement.get("stub") else []),
    ]


def _save(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    engagement: dict[str, Any],
    name: str,
    period: str,
    computed: Computed,
) -> dict[str, Any]:
    if name == tb.NAME:
        return tb_queries.save(run, company, con, engagement, period, computed)
    gated = name not in NOT_GATED
    result = store.save(run, con, engagement, name, period, computed, total=gated)
    return result | {"to_read": not gated}


def run_new(run: Run, company: str, name: str, period: str | None) -> list[dict[str, Any]]:
    """Run one of this package's reconciliations for the period (default: every period it applies
    to), in one transaction, after backing up the company database. E803 without an open
    engagement; E840 when it cannot run (E812 for tb_vs_statements on a period that is not annual
    or lacks its trial balance or statements)."""
    with company_database(run, company, write=True) as con:
        return _run_on(run, company, con, name, period)


def _run_on(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, name: str, period: str | None
) -> list[dict[str, Any]]:
    """`run_new` on an open write connection: its own transaction, committed or rolled back."""
    compute, applies = RECONCILIATIONS[name]
    with transaction(con):
        engagement = require_open(con, company)
        periods = periods_of(engagement)
        if period is not None and period not in periods:
            raise ReconCannotRun(
                f"{period} is not a period of {company}'s open engagement ({', '.join(periods)}); "
                "nothing recorded"
            )
        chosen = [period] if period else [p for p in periods if applies(con, engagement, p)]
        if not chosen and (elsewhere := _files_elsewhere(con, engagement["engagement_id"])):
            raise ReconCannotRun(
                wording.files_stay_with_engagement(company, engagement["engagement_id"], *elsewhere)
            )
        if not chosen:
            raise ReconCannotRun(
                f"{company}: {name} has no period with its inputs loaded (see `fin status "
                f"{company}`); nothing recorded"
            )
        results = [
            _save(run, company, con, engagement, name, p, compute(con, company, engagement, p))
            for p in chosen
        ]
    for result in results:
        run.event(
            "reconcile",
            headline(result),
            context={"company": company, "recon_id": result["recon_id"]},
        )
    return results


def _files_elsewhere(con: duckdb.DuckDBPyConnection, engagement_id: int) -> tuple[int, int] | None:
    """(the latest other engagement with loaded source files, how many) when this engagement has
    none loaded and another has: the cause of E840 in a new engagement (DI-8). Else None."""
    row = con.execute(
        "WITH other AS (SELECT max(engagement_id) AS e FROM source_files "
        "WHERE status = 'loaded' AND engagement_id <> ?) "
        "SELECT (SELECT count(*) FROM source_files WHERE status = 'loaded' AND engagement_id = ?), "
        "e, (SELECT count(*) FROM source_files s "
        "WHERE s.status = 'loaded' AND s.engagement_id = e) FROM other",
        [engagement_id, engagement_id],
    ).fetchone()
    if row is None or row[0] or row[1] is None:
        return None
    return int(row[1]), int(row[2])


def run_all(run: Run, company: str, period: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    """Every reconciliation for the periods it applies to, tb_vs_statements first, then the
    confirmed saved compare checks: (results, the E840 and E722 messages of the ones that could
    not run, for example no ledger confirmed to revenue yet). The company database is backed up
    once, before the first, so the backup holds it as it was before the command; each
    reconciliation and check is then its own transaction, so one that is refused leaves the others
    stored. E840 when none ran; E721, after the others ran and were stored, when a saved check
    failed."""
    from fin.reconcile import saved_checks

    results: list[dict[str, Any]] = []
    not_run: list[str] = []
    failed: list[str] = []
    with company_database(run, company, write=True) as con:
        engagement = require_open(con, company)
        periods = [p for p in periods_of(engagement) if period in (None, p)]
        todo = [
            name
            for name, (_, applies) in RECONCILIATIONS.items()
            if any(applies(con, engagement, p) for p in periods)
        ]
        elsewhere = _files_elsewhere(con, engagement["engagement_id"])
        for name in todo:
            try:
                results += _run_on(run, company, con, name, period)
            except ReconCannotRun as error:
                not_run.append(str(error))
        for name in saved_checks.names(con, run.root):
            try:
                results += saved_checks.run_on(run, company, con, name, period)
            except (ReconCannotRun, SavedCheckUnknown) as error:
                not_run.append(f"{error.code}: {error.message}")
            except SavedCheckFailed as error:
                failed.append(error.message)
    if failed:
        ran = f"The other reconciliations ran and are stored ({len(results)} runs)"
        said = f"{'; '.join(failed)}. {ran}"
        raise SavedCheckFailed(wording.check_failed(said, company))
    if not results and elsewhere is not None:
        raise ReconCannotRun(
            wording.files_stay_with_engagement(company, engagement["engagement_id"], *elsewhere)
        )
    if not results:
        raise ReconCannotRun(
            f"{company}: no reconciliation has its inputs loaded (a trial balance with statements, "
            "Ledger Vouchers with registers, or payroll); nothing recorded"
            + "".join(f"; {message}" for message in not_run)
        )
    return results, not_run

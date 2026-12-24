"""The reconciliation `tb_vs_statements` (`fin reconcile`, docs/product.md D2), one of
`fin.reconcile.RECONCILIATIONS`.

For each audited (annual) period with a loaded trial balance, its ledger closing balances (debit -
credit) roll up through the confirmed ledger mappings (`fin.diligence.ledgers`) and are compared
with the audited standalone statement figures (`current_facts`), one line per account:

- the statement's detail lines are its figures with no figure below them in the dictionary tree;
  a ledger's balance goes to the nearest of its account and the subtotals above it that is one,
  else to its own account (a left_only line). A detail line no ledger reaches is right_only;
- Tally's trial balance lists the year's income and expense ledgers beside the opening "Profit &
  Loss A/c", so the year's profit from the profit and loss ledgers also rolls into other equity
  (`RETAINED`), as the balance sheet shows it;
- a ledger not confirmed to an account is an `unmapped` line: flagged, never guessed.

`compute` writes nothing; its run is saved by `fin.reconcile.tb_queries`, which drafts the
accountant queries for its lines, and its input hash is `fin.reconcile.base.input_hash` like every
reconciliation's. It is gate G1's, not G2's (`fin.reconcile.NOT_GATED`). The dictionary is the one
of the data folder that holds the company database.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import ReconNotPossible
from fin.db.conn import remembered
from fin.diligence.ledgers import STATEMENTS, lineage, side
from fin.map.dictionary import Account, load_accounts
from fin.playbook.values import location
from fin.reconcile.base import ZERO, Computed, difference_of, kind_of, rows_text

NAME = "tb_vs_statements"
SCOPE = "standalone"
RETAINED = "other_equity"


@dataclass(frozen=True)
class Ledger:
    sheet: str
    row: int
    name: str
    net: Decimal
    account: str | None


def trial_balance(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> Any:
    """The loaded trial balance of the period: (file_id, file_name), or None."""
    return con.execute(
        "SELECT file_id, file_name FROM source_files WHERE engagement_id = ? AND period = ? "
        "AND kind = 'trial_balance' AND status = 'loaded'",
        [engagement_id, period],
    ).fetchone()


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    """Whether the period is annual and has a loaded trial balance and statement figures."""
    return bool(
        period in engagement["periods"].split(",")
        and trial_balance(con, engagement["engagement_id"], period)
        and statement_figures(con, period)
    )


def _ledgers(con: duckdb.DuckDBPyConnection, file_id: int) -> list[Ledger]:
    rows = con.execute(
        'SELECT t.sheet, t."row", t.ledger, t.closing_debit - t.closing_credit, '
        "CASE WHEN m.status = 'confirmed' THEN m.account END FROM trial_balance t "
        "LEFT JOIN ledger_accounts m ON m.ledger = t.ledger "
        "WHERE t.file_id = ? AND t.row_type = 'ledger' ORDER BY t.sheet, t.\"row\"",
        [file_id],
    ).fetchall()
    return [Ledger(*row) for row in rows]


def statement_figures(
    con: duckdb.DuckDBPyConnection, period: str
) -> list[tuple[str, Decimal, str]]:
    """(account, value, source) of the period's standalone statement figures: every figure of
    `current_facts`, as `fin statements` shows them, a figure the user stated included (its
    source "stated #<id>"); a document's figure names each fact's file and sheet!cell or page
    (`fact_sources`). Read once per state of the database (`remembered`)."""
    return remembered(con, ("statement figures", period), lambda: _statement_figures(con, period))


def _statement_figures(
    con: duckdb.DuckDBPyConnection, period: str
) -> list[tuple[str, Decimal, str]]:
    return con.execute(
        "SELECT c.account, c.value, CASE WHEN c.stated_id IS NOT NULL "
        "THEN 'stated #' || c.stated_id ELSE (SELECT string_agg(s.source_file || ' ' || "
        "s.source_ref, '; ' ORDER BY s.fact_id) FROM fact_sources s "
        "WHERE list_contains(c.fact_ids, s.fact_id)) END "
        "FROM current_facts c WHERE c.period = ? AND c.scope = ? ORDER BY c.account",
        [period, SCOPE],
    ).fetchall()


def dictionary_of(con: duckdb.DuckDBPyConnection, company: str) -> dict[str, Account]:
    """The dictionary of the data folder the company database is in. E812 outside one."""
    row = con.execute(
        "SELECT path FROM duckdb_databases() WHERE database_name = current_database()"
    ).fetchone()
    root = location(Path(row[0]))[0] if row and row[0] else None
    if root is None:
        raise ReconNotPossible(f"{company}: its database is not in a data folder; nothing recorded")
    return load_accounts(root)


def compute(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """The lines of the period (nothing written). E812 for a period that is not annual, or with
    no loaded trial balance or no audited standalone statement figures."""
    periods = engagement["periods"].split(",")
    if period not in periods:
        raise ReconNotPossible(
            f"{period} is not an annual period of {company}'s open engagement "
            f"({', '.join(periods)}); the stub has no audited statement (its figures: the "
            "stub_figures view). Nothing recorded"
        )
    tb = trial_balance(con, engagement["engagement_id"], period)
    if tb is None:
        raise ReconNotPossible(
            f"{company} {period}: no loaded trial balance (`fin ingest {company} <file> --kind "
            "trial_balance`); nothing recorded"
        )
    figures = statement_figures(con, period)
    if not figures:
        raise ReconNotPossible(
            f"{company} {period}: no audited standalone statement figures to compare with; "
            "nothing recorded"
        )
    lines = build_lines(dictionary_of(con, company), tb[1], _ledgers(con, tb[0]), figures)
    return Computed(lines, tb[0], None, sum(1 for line in lines if line["kind"] == "unmapped"))


def _rows_text(file_name: str, refs: list[tuple[str, int]], profit_ledgers: int) -> str:
    parts = [rows_text([(file_name, sheet, row) for sheet, row in refs]) or ""]
    if profit_ledgers:
        parts.append(f"the year's profit from {profit_ledgers} profit and loss ledgers")
    return "; ".join(part for part in parts if part)


def build_lines(
    accounts: dict[str, Account],
    file_name: str,
    ledgers: list[Ledger],
    figures: list[tuple[str, Decimal, str]],
) -> list[dict[str, Any]]:
    """The reconciliation lines (the columns `fin.reconcile.store.insert_lines` writes)."""
    shown = {
        a: (v, s)
        for a, v, s in figures
        if a in accounts and accounts[a].statement in STATEMENTS and accounts[a].unit == "rupees"
    }
    detail = {a for a in shown if not any(a in lineage(accounts, b)[1:] for b in shown)}
    totals, unmapped = _roll_up(accounts, detail, ledgers)
    order = {name: i for i, name in enumerate(accounts)}
    lines = [
        _line(file_name, account, totals.get(account), shown.get(account))
        for account in sorted(set(totals) | detail, key=lambda a: order.get(a, len(order)))
    ]
    for ledger in unmapped:
        lines.append(
            {
                "kind": "unmapped",
                "account": None,
                "ledger": ledger.name,
                "left_amount": ledger.net,
                "right_amount": None,
                "difference": ledger.net,
                "left_source": f"{file_name} {ledger.sheet}!{ledger.row}",
                "right_source": None,
            }
        )
    return lines


def _roll_up(
    accounts: dict[str, Account], detail: set[str], ledgers: list[Ledger]
) -> tuple[dict[str, list[Any]], list[Ledger]]:
    """({account: [amount, [(sheet, row)], profit ledgers]}, the unmapped ledgers)."""
    totals: dict[str, list[Any]] = {}

    def add(account: str, ledger: Ledger, direct: bool) -> None:
        target = next((a for a in lineage(accounts, account) if a in detail), account)
        line = totals.setdefault(target, [ZERO, [], 0])
        line[0] += ledger.net * side(accounts, target)
        if direct:
            line[1].append((ledger.sheet, ledger.row))
        else:
            line[2] += 1

    unmapped = []
    for ledger in ledgers:
        if ledger.account is None or ledger.account not in accounts:
            unmapped.append(ledger)
            continue
        add(ledger.account, ledger, True)
        if accounts[ledger.account].statement == "profit_and_loss" and RETAINED in accounts:
            add(RETAINED, ledger, False)
    return totals, unmapped


def _line(
    file_name: str, account: str, total: list[Any] | None, shown: tuple[Decimal, str] | None
) -> dict[str, Any]:
    left = total[0] if total else None
    right = shown[0] if shown else None
    kind = kind_of(left, right)
    source = _rows_text(file_name, total[1], total[2]) if total else None
    return {
        "kind": kind,
        "account": account,
        "ledger": None,
        "left_amount": left,
        "right_amount": right,
        "difference": difference_of(kind, left, right),
        "left_source": source or None,
        "right_source": shown[1] if shown else None,
    }

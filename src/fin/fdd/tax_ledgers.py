"""Tax ledger classes (`fin map tax`; `fin review ... --tax`), docs/product.md F6.

Claude proposes which trial balance ledgers are GST output, GST input, GST settlement (the net
payable the output and input ledgers are closed to each month, or an electronic cash or credit
ledger: its journals are no output tax and no reconciliation counts them), RCM, TDS, income tax or
MAT credit ledgers (`propose`: {ledger, class, confidence, reason}); nothing is applied. The user
confirms (`confirm`, `--tax-class` to choose another) or rejects (`reject`) them in review
(`fin.diligence.mapping_table`, scope 'tax'); fin never confirms one on its own. Only confirmed
classes are read: by the GST reconciliations (`fin.reconcile.gst`) and the `tax_ledger_balances`
and `tax_charge` views (db/schema/fdd_gst.sql). A ledger is one of the loaded trial balances'
ledgers, as filed.
"""

import re
from typing import Any

import duckdb

from fin.audit.errors import TaxLedgerInvalid
from fin.audit.logger import Run
from fin.db.rows import fetch_dicts, remembered_dicts
from fin.diligence import mapping_table
from fin.diligence.engagement import company_database

CLASSES = ("gst_output", "gst_input", "gst_settlement", "rcm", "tds", "income_tax", "mat_credit")
_SELECT = (
    "SELECT x.*, a.group_name FROM tax_ledgers x LEFT JOIN ledger_accounts a ON a.ledger = x.ledger"
)


def check_class(value: Any, what: str) -> str:
    if value not in CLASSES:
        raise TaxLedgerInvalid(f"{what}: class {value!r} is not one of {', '.join(CLASSES)}")
    return str(value)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The tax ledger rows by id (only the proposed ones when `open_only`), with their group."""
    where = " WHERE x.status = 'proposed'" if open_only else ""
    return remembered_dicts(con, f"{_SELECT}{where} ORDER BY x.tax_ledger_id")


def list_rows(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


UNCLASSIFIED = """
SELECT ledger, group_name, coalesce(account IN ('trade_receivables', 'trade_payables'), false)
    OR regexp_matches(concat_ws(' ', group_name, parent_group), '(?i)sundry (debtor|creditor)')
    AS party
FROM ledger_accounts
WHERE ledger NOT IN (SELECT ledger FROM tax_ledgers WHERE status <> 'rejected')
ORDER BY ledger_id
"""


def unclassified(run: Run, company: str, parties: bool = False) -> tuple[list[dict[str, Any]], int]:
    """The trial balance ledgers with no tax class proposed or confirmed, with their group: what
    Claude reads to propose. Customers' and vendors' ledgers hold no tax: they are left out unless
    `parties`. Returns the rows and how many were left out."""
    with company_database(run, company) as con:
        rows = fetch_dicts(
            con,
            UNCLASSIFIED,
        )
    kept = [row for row in rows if not row.pop("party") or parties]
    return kept, len(rows) - len(kept)


TAX = re.compile(r"tax|\b(?:[cis]?gst|tds|tcs|cess|vat|mat|rcm|itc|dut(?:y|ies))\b", re.IGNORECASE)


def may_be_tax(row: dict[str, Any]) -> bool:
    """Whether the ledger's name or group speaks of a tax: the ones worth reading for a class."""
    return bool(TAX.search(f"{row['ledger']} {row['group_name'] or ''}"))


def by_group(rows: list[dict[str, Any]]) -> list[str]:
    """A line per group with its ledgers as filed."""
    found: dict[str, list[str]] = {}
    for row in rows:
        found.setdefault(row["group_name"] or "no group", []).append(repr(row["ledger"]))
    return [f"  {group}: {', '.join(names)}" for group, names in found.items()]


SPEC = mapping_table.Spec(
    table="tax_ledgers",
    id_col="tax_ledger_id",
    label_col="ledger",
    value_col="tax_class",
    fields=("ledger", "class"),
    noun="tax ledger",
    section="tax ledger class",
    scope="tax",
    error=TaxLedgerInvalid,
    source="a trial balance ledger fin has loaded (`fin map tax <company>` lists them)",
    change="--tax --tax-class <class>",
    unknown=lambda ids: f"no tax ledger with id {ids} (`fin review list <co> --tax --all`)",
    no_value=lambda i: f"tax ledger #{i} has no proposed class; give one with --tax-class",
    closed=True,
    candidates="SELECT ledger FROM ledger_accounts",
    select=_SELECT,
)


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals; nothing is confirmed. All or nothing: a bad proposal (E951)
    stores none. Returns how many were stored."""
    return mapping_table.propose(run, company, SPEC, proposals, check_class)


def confirm(
    run: Run, company: str, ids: list[int], tax_class: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the proposed classes (or `tax_class` instead), all or nothing. E951 for an unknown
    id or class, or a rejected row with no `tax_class`."""
    return mapping_table.confirm(run, company, SPEC, ids, tax_class, actor=actor, check=check_class)


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the proposals, all or nothing (E951 for an unknown id): the ledger has no class."""
    return mapping_table.reject(run, company, SPEC, ids, actor=actor)


def format_row(row: dict[str, Any]) -> str:
    line = f"tax ledger #{row['tax_ledger_id']} [{row['status']}] {row['ledger']!r}"
    line += f" ({row['group_name'] or 'no group'}) -> {row['tax_class'] or 'no class'}"
    if row["status"] == "proposed" and row["confidence"] is not None:
        line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

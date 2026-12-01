"""Contract coverage (`fin contracts coverage`, docs/product.md F1): do the biggest customers and
vendors have a contract on file, and what do the contracts say.

The view `contract_coverage` (db/schema/fdd_contracts.sql) ranks every customer (core revenue) and
vendor (purchases) of the last annual period; this shows the top of each, as many as the playbook
rule `top_customers` says (named with its source). `coverage` is the data function the FDD report
calls.
"""

from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, require_open, rupees
from fin.playbook import values


def coverage(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[dict[str, Any]]:
    """The top customers and top vendors (rule top_customers) of the latest engagement's last
    period, by rank, each row with the rule as `rule`."""
    top = values.read(con, "top_customers")
    rows = fetch_dicts(
        con,
        "SELECT * FROM contract_coverage WHERE engagement_id = ? AND rank <= ? "
        "ORDER BY party_kind, rank",
        [engagement_id, top.value],
    )
    return [row | {"rule": values.note(top)} for row in rows]


def show(run: Run, company: str) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return coverage(con, require_open(con, company)["engagement_id"])


def _flag(value: bool | None, yes: str) -> str:
    if value is None:
        return "not read"
    return yes if value else "no"


def format_row(row: dict[str, Any]) -> str:
    head = f"{row['party_kind']} #{row['rank']} {row['counterparty']} {rupees(row['amount_inr'])}"
    if not row["contract_on_file"]:
        return f"{head}: no contract on file"
    if row["expired"]:
        expiry = f"ended {row['end_date']}, before the period end"
    elif row["expires_within_12m"]:
        expiry = f"ends {row['end_date']}, within 12 months of the period end"
    else:
        expiry = f"ends {row['end_date']}"
    lock = row["lock_in_left_months"]
    return (
        f"{head}: contract #{row['contract_id']} {expiry}; auto-renew "
        f"{_flag(row['auto_renew'], 'yes')}; change of control "
        f"{_flag(row['change_of_control'], 'clause')}; lock-in left "
        f"{'not read' if lock is None else f'{lock} months'} ({row['file_name']} p.{row['page']})"
    )


def format_coverage(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "no customers or vendors: load the registers (`fin ingest --kind registers`)"
    period = rows[0]["period"]
    head = f"contract coverage, {period} (period end {rows[0]['period_end']}; {rows[0]['rule']}):"
    return head + "\n" + "\n".join(format_row(row) for row in rows)

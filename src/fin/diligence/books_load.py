"""Loading the books: a trial balance, and the Ledger Vouchers behind it (`fin.diligence.sources`;
what their rows mean is `fin.diligence.tally`'s)."""

from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.db.rows import insert_rows
from fin.diligence import hygiene, tally, vouchers
from fin.extract.ledger import Table
from fin.findings import record

SHOWN = 5
SAME = """
WITH figures AS (
    SELECT file_id, count(*) AS ledgers,
        bit_xor(hash(ledger, closing_debit, closing_credit)) AS mark
    FROM trial_balance WHERE row_type = 'ledger' GROUP BY file_id
)
SELECT DISTINCT s.file_name, s.period, s.status
FROM figures f JOIN figures o ON o.ledgers = f.ledgers AND o.mark = f.mark
    AND o.file_id <> f.file_id
JOIN source_files s ON s.file_id = o.file_id
WHERE f.file_id = ? AND s.engagement_id = ? AND s.sha256 <> ?
ORDER BY s.file_name
"""


def named(items: list[str]) -> str:
    """The first names of a list, and how many more there are."""
    more = f" and {len(items) - SHOWN} more" if len(items) > SHOWN else ""
    return ", ".join(items[:SHOWN]) + more


def tb_ledgers(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> list[str]:
    """The ledgers (as stored) of the loaded trial balance of the period, in row order."""
    return [
        ledger
        for (ledger,) in con.execute(
            "SELECT t.ledger FROM trial_balance t JOIN source_files s ON s.file_id = t.file_id "
            "WHERE s.status = 'loaded' AND s.kind = 'trial_balance' AND s.engagement_id = ? "
            "AND s.period = ? AND t.row_type = 'ledger' ORDER BY t.sheet, t.row",
            [engagement_id, period],
        ).fetchall()
    ]


def _same_as(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> str:
    """The other trial balances of the engagement (loaded, held or replaced) with exactly the
    ledgers and balances of this one: a copy filed under another year's name looks like that."""
    found = con.execute(SAME, [file["file_id"], file["engagement_id"], file["sha256"]]).fetchall()
    if not found:
        return ""
    said = ", ".join(f"{name} ({period}, {status})" for name, period, status in found)
    return f"; SAME LEDGERS AND BALANCES as {said}: ask which year it is"


def load_tb(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    table: Table,
    file: dict[str, Any],
) -> list[str]:
    """Insert the trial balance rows and its group findings; the lines to show."""
    file_id, name, period = file["file_id"], file["file_name"], file["period"]
    rows = tally.trial_balance_rows(table, name)
    names = [r.name for r in rows]

    def stored(index: int | None) -> str | None:
        return names[index] if index is not None else None

    out = []
    for i, r in enumerate(rows):
        if r.row_type == "group":
            group, parent, ledger = names[i], stored(r.group), None
        else:
            up = rows[r.group].group if r.group is not None else None
            group, parent = r.filed_group or stored(r.group), r.filed_parent or stored(up)
            group, parent, ledger = group or None, parent or None, names[i]
        out.append(
            [
                file_id,
                r.sheet,
                r.row,
                period,
                r.row_type,
                group,
                parent,
                ledger,
                r.debit,
                r.credit,
                run.run_id,
                *(r.opening or (None, None)),
            ]
        )
    insert_rows(
        con,
        "trial_balance",
        out,
        'file_id, sheet, "row", period, row_type, group_name, parent_group, ledger, '
        "closing_debit, closing_credit, run_id, opening_debit, opening_credit",
    )
    same = _same_as(con, file)
    findings = tally.group_sum_findings(rows, names, name, period)
    where = "file_id = ? AND check_name = 'tb_group_sum'"
    record(run, company, con, findings, where, [file_id], file_id)
    ledgers = sum(1 for r in rows if r.row_type == "ledger")
    groups = len(rows) - ledgers or len({r.filed_group for r in rows if r.filed_group})
    lines = [
        f"trial balance {period}: {ledgers} ledgers in {groups} groups, "
        f"{len(findings)} findings{same}"
    ]
    if alone := [r.name for r in rows if r.filed_group == r.name and len(rows) > ledgers]:
        lines.append(
            f"groups with a balance and no ledger under them, each one line of its name: "
            f"{named(alone)}"
        )
    if findings:
        lines.append(
            f"{len(findings)} groups are not the sum of the ledgers under them (rows kept as "
            f"filed; findings, not failures): `fin findings list {company}`"
        )
    unbalanced = hygiene.unbalanced(con, rows, names, file)
    where = f"file_id = ? AND check_name = '{hygiene.UNBALANCED}'"
    record(run, company, con, unbalanced, where, [file_id], file_id)
    lines.extend(f"finding: {f['message']}: `fin findings list {company}`" for f in unbalanced)
    return lines


def load_lv(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    table: Table,
    file: dict[str, Any],
    tb: list[str],
) -> list[str]:
    """Insert the Ledger Vouchers lines and record the blocks that do not add up (findings); the
    lines to show, with the trial balance's ledgers (`tb`, as stored) missing from it and its
    ledgers not in the trial balance."""
    file_id, name, period = file["file_id"], file["file_name"], file["period"]
    entries, blocks = vouchers.read_lines(table, name)
    in_tb = set(tb)
    outside = list(dict.fromkeys(e.ledger for e in [*blocks, *entries] if e.ledger not in in_tb))
    insert_rows(
        con,
        "ledger_entries",
        [
            [
                file_id,
                e.sheet,
                e.row,
                e.ledger,
                e.date,
                e.particulars or None,
                e.voucher_type or None,
                e.voucher_no or None,
                e.debit,
                e.credit,
                run.run_id,
                e.narration or None,
                e.reference or None,
            ]
            for e in entries
        ],
        'file_id, sheet, "row", ledger, entry_date, particulars, voucher_type, voucher_no, '
        "debit, credit, run_id, narration, reference",
    )
    insert_rows(
        con,
        "ledger_blocks",
        [[file_id, b.sheet, b.row, b.ledger, b.opening, b.closing] for b in blocks],
        'file_id, sheet, "row", ledger, opening, closing',
    )
    findings = tally.block_sum_findings(blocks, name, period)
    where = "file_id = ? AND check_name = 'ledger_block_sum'"
    record(run, company, con, findings, where, [file_id], file_id)
    engagement_id = file["engagement_id"]
    rule = hygiene.books_end_rule(run.root, company, engagement_id)
    tb_file = hygiene.tb_file_name(con, engagement_id, period)
    unread = vouchers.is_day_book(table) and not entries
    short = [] if unread else hygiene.cut_short(entries, file, tb_file, rule)
    where = f"file_id = ? AND check_name = '{hygiene.CUT_SHORT}'"
    record(run, company, con, short, where, [file_id], file_id)
    present = {b.ledger for b in blocks}
    missing = [ledger for ledger in tb if ledger not in present]
    lines = [f"ledger vouchers {period}: {len(entries)} lines in {len(present)} ledgers"]
    if findings:
        lines.append(
            f"{len(findings)} ledgers' printed closing balance is not their opening plus their "
            f"vouchers (rows kept as filed; findings, not failures): `fin findings list {company}`"
        )
    if outside and tb:
        lines.append(f"{len(outside)} ledgers not in the {period} trial balance: {named(outside)}")
    by_line = vouchers.is_flat(table) or vouchers.is_day_book(table)
    if missing and by_line:
        lines.append(
            f"{len(missing)} trial balance ledgers have no line in it: an export by voucher line "
            f"does not show a ledger with no movement: {named(missing)}"
        )
    elif missing:
        lines.append(
            f"{len(missing)} trial balance ledgers are missing from it (ask for the Ledger "
            f"Vouchers export with all ledgers): {named(missing)}"
        )
    elif tb:
        lines.append(f"every {period} trial balance ledger is in it")
    else:
        lines.append(
            f"no {period} trial balance is loaded, so its ledgers were not checked against one; "
            f"`fin reconcile {company}` compares them once it is"
        )
    lines.extend(f"finding: {f['message']}: `fin findings list {company}`" for f in short)
    return lines

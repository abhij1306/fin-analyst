"""`fin ingest <co> <file> --kind <kind>`: load a diligence source file (trial_balance,
ledger_vouchers, registers, payroll, orderbook, fixed_assets or stock).
A GST return summary (`--kind gst`) is stored as its return, 'gstr1' or 'gstr3b' (`fin.fdd.gst`),
and a GSTR-2B statement as 'gstr2b' (`fin.fdd.gstr2b`, SPEC-20).

For one file, `ingest_source`:

1. Needs an open engagement (E803), refuses a file already loaded (same sha256, E105, even when
   superseded) and reads it with a column profile (`fin.extract.ledger`; E807 when no profile
   matches, its header lines listed). A row or cell fin cannot read is left out or stored blank,
   never refused: each is a finding on the file (`fin.unread`).
2. Checks the period its header lines give is an annual period of the open engagement, or exactly
   its stub (basis unaudited: unaudited management accounts) (E808). A payroll snapshot has one
   date, which must fall in an annual period or the stub (`fin.diligence.payroll`); so does an
   orderbook (F7, `fin.diligence.orderbook`).
   Ledger Vouchers are checked against their period's trial balance; loaded before it, they load
   unchecked, and `fin reconcile` compares them once it is loaded. A registers workbook has
   no period header: its period comes from its invoice dates (`fin.diligence.registers`). A GST
   file may cover any whole months of one period (the portal's GSTR-2B is monthly).
3. Copies the original to `archive/<company>/<sha256>.<ext>`.
4. In ONE transaction: adds the `source_files` row, the rows (`fin.diligence.tally`) with sheet and
   row, the client's masked fields as tokens (`fin.diligence.mask`), the trial balance's group
   findings, and marks an
   earlier file of the same kind and period superseded (and its findings); registers and GST
   months load beside the earlier ones (`fin.diligence.overlap`). A trial balance adds its
   new ledgers to `ledger_accounts` as pending (`fin.diligence.ledgers`). A file with open
   `not_read` or `source_overlap` findings is held instead, superseding nothing until they
   are accepted
   (`fin.diligence.loading.settle`). Any error rolls it back.

With `dry` (`fin profile propose`, `fin.services.profiles.preview`) the same load runs with a draft
profile in a transaction that is rolled back, nothing archived or logged as loaded: it returns what
the load would store (`fin.diligence.preview`).

The data-pack hygiene checks (`fin.diligence.hygiene`) run on a trial balance, Ledger Vouchers
and registers as they load; a fixed-asset register (`fin.diligence.fixed_assets`) is compared with
the other loaded registers for a rate change, and a stock summary's total
(`fin.diligence.stock`) with the inventories of its period. Each is a finding, never a repair.

It returns what was loaded: the ledgers present, and for Ledger Vouchers the trial balance ledgers
missing from it (ask the user for the export with all ledgers) and its ledgers not in the trial
balance.
"""

from datetime import date
from pathlib import Path
from typing import Any

import duckdb

from fin import period_conflicts, periods
from fin.audit.errors import SourcePeriodInvalid
from fin.audit.logger import Run
from fin.config import Config
from fin.db.conn import connect, scoped
from fin.db.rows import insert_rows
from fin.diligence import (
    customers,
    fixed_assets,
    hygiene,
    ledgers,
    orderbook,
    payroll,
    preview,
    product_classes,
    registers,
    stock,
    stock_groups,
    tally,
)
from fin.diligence.bank_mask import mask_ledgers
from fin.diligence.engagement import period_on, require_open
from fin.diligence.loading import (
    Loaded,
    Read,
    add_file,
    archive_copy,
    archive_target,
    cross_checks,
    head_line,
    log_load,
    record_unread,
    refuse_duplicate,
    settle,
)
from fin.diligence.mask import Masker
from fin.diligence.stub import UNAUDITED
from fin.extract import date_swap
from fin.extract.ledger import Table, read_table
from fin.extract.periods import define_year
from fin.extract.profile_store import Choice, remember
from fin.extract.registers import read_registers
from fin.fdd import gst, gstr2b
from fin.findings import record
from fin.ingest import sha256_of
from fin.ingest_read import GivenUnit
from fin.paths import company_db_path
from fin.periods import Calendar, month_end, months_between
from fin.plain.load import NO_PROFILE, UNMASKED
from fin.unread import collecting


def period_of_file(
    table: Table, engagement: dict[str, Any], cal: Calendar, name: str, kind: str = ""
) -> tuple[str, str]:
    """(the engagement period the export covers, its basis): an annual period in scope ('audited')
    or the stub ('unaudited'). An export of twelve months or more that is no year of the calendar
    defines one in `cal` (`fin.periods`: a long first year, a change of year end; a defined year it
    overlaps gives way there, and the load holds the file, `fin.period_conflicts`). E808 unless it
    is a year in scope or exactly the stub, or, for a GST return, whole months of one of them."""
    periods = engagement["periods"].split(",")
    start, end = table.start, table.end
    stub = engagement.get("stub")
    if stub and (start, end) == (engagement["stub_start"], engagement["stub_end"]):
        return stub, "unaudited"
    year = cal.find(start, end)
    whole = start.day == 1 and end == month_end(end)
    if (year is None or year.kind != "year") and whole and months_between(start, end) >= 12:
        year = define_year(cal, (start, end), name, SourcePeriodInvalid)
    period = year.label if year is not None and year.kind == "year" else None
    if period is None and kind == "gst" and whole:
        first, last = (period_on(day, engagement, cal) for day in (start, end))
        period = first if first == last else None
        if period is not None and period == stub:
            return period, "unaudited"
    if period is not None and period in periods:
        return period, "audited"
    what = f"the fiscal year {period}" if period else "not a full fiscal year"
    scope = ", ".join(periods)
    if stub:
        scope += (
            f"; stub {stub}, {engagement['stub_start'].isoformat()} to "
            f"{engagement['stub_end'].isoformat()}"
        )
    raise SourcePeriodInvalid(
        f"{name}: its header gives {start.isoformat()} to {end.isoformat()} ({what}), which is "
        f"not a period of the open engagement ({scope}). Nothing loaded"
    )


def _tb_ledgers(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> list[str]:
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


def _load_tb(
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
            group, parent, ledger = stored(r.group), stored(up), names[i]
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
            ]
        )
    insert_rows(
        con,
        "trial_balance",
        out,
        'file_id, sheet, "row", period, row_type, group_name, parent_group, ledger, '
        "closing_debit, closing_credit, run_id",
    )
    findings = tally.group_sum_findings(rows, names, name, period)
    where = "file_id = ? AND check_name = 'tb_group_sum'"
    record(run, company, con, findings, where, [file_id], file_id)
    ledgers = sum(1 for r in rows if r.row_type == "ledger")
    lines = [
        f"trial balance {period}: {ledgers} ledgers in {len(rows) - ledgers} groups, "
        f"{len(findings)} findings"
    ]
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


def _load_lv(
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
    entries, blocks = tally.ledger_entries(table, name)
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
            ]
            for e in entries
        ],
        'file_id, sheet, "row", ledger, entry_date, particulars, voucher_type, voucher_no, '
        "debit, credit, run_id",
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
    short = hygiene.cut_short(entries, file, tb_file, rule)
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
        lines.append(
            f"{len(outside)} ledgers not in the {period} trial balance: {', '.join(outside)}"
        )
    if missing:
        lines.append(
            f"{len(missing)} trial balance ledgers are missing from it (ask for the Ledger "
            f"Vouchers export with all ledgers): {', '.join(missing)}"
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


def _load_payroll(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    table: Table,
    file: dict[str, Any],
    masker: Masker,
) -> list[str]:
    """Insert the payroll snapshot rows (names and codes as tokens); the lines to show."""
    insert_rows(
        con, "payroll_lines", payroll.rows(table, file, run.run_id, masker), payroll.COLUMNS
    )
    return payroll.summary(con, company, file, masker)


def _read_source(
    path: Path,
    kind: str,
    profile: Choice,
    engagement: dict[str, Any],
    cal: Calendar,
    unit: tuple[Path, GivenUnit | None, str],
    swap: bool,
) -> tuple[Any, tuple[str, str, date, date, Read], preview.Headers, list[str]]:
    """The file's content (a register, or the table), (period, basis, start, end, the profile and
    unit read), its column headers and what its reading left out. `unit`: (the data folder, the
    user's unit answer, the company); `swap`: `fin.extract.date_swap`."""
    name, (root, given, company) = path.name, unit
    if kind == "registers":
        reg_table = read_registers(path, profile, root=root, given=given, company=company)
        every = [r for rows in reg_table.rows.values() for r in rows]
        said = date_swap.settle(every, kind, reg_table.profile, name, swap=swap)
        parsed = registers.parse(reg_table, name)
        period, basis, start, end = registers.file_period(parsed.lines, engagement, cal)
        read = Read(reg_table.profile, reg_table.unit_from)
        found = (period, basis, start, end, read)
        return parsed, found, reg_table.headers, [*reg_table.said, *said]
    table = read_table(path, kind, profile, root=root, given=given, company=company)
    said = date_swap.settle(table.rows, kind, table.profile, name, swap=swap)
    if kind in ("payroll", "orderbook"):
        period, basis = payroll.snapshot_period(table, engagement, cal, name)
    else:
        period, basis = period_of_file(table, engagement, cal, name, kind)
    read = Read(table.profile, table.unit_from)
    found = (period, basis, table.start, table.end, read)
    return table, found, table.headers, [*table.said, *said]


def _load_source(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    kind: str,
    content: Any,
    file: dict[str, Any],
    masking: tuple[list[str], Masker],
    when: tuple[dict[str, Any], Calendar],
) -> list[str]:
    """Load the content by kind; the lines for the load's summary. `masking`: (the period's trial
    balance ledgers, masker). `when`: (engagement, fiscal year start month)."""
    tb, masker = masking
    if kind == "trial_balance":
        lines = _load_tb(run, company, con, content, file)
        added = ledgers.sync(con, run.run_id)
        if added:
            lines.append(
                f"{added} new ledgers waiting for an account (`fin map ledgers {company}`)"
            )
        return lines
    if kind == "payroll":
        return _load_payroll(run, company, con, content, file, masker)
    if kind == "orderbook":
        insert_rows(
            con,
            "orderbook_lines",
            orderbook.rows(content, file, run.run_id, masker),
            orderbook.COLUMNS,
        )
        return orderbook.summary(con, file, masker)
    if kind == "gstr2b":
        return gstr2b.load(run, con, content, file, masker)
    if kind in gst.RETURNS:
        return gst.load(run, con, content, file)
    if kind == "stock":
        insert_rows(con, "stock_lines", stock.rows(content, file, run.run_id), stock.COLUMNS)
        lines = stock.summary(con, file)
        if added := stock_groups.sync(con, run.run_id):
            lines.append(
                f"{added} new stock groups waiting for a class (`fin map stock {company}`)"
            )
        return lines
    if kind == "fixed_assets":
        values = fixed_assets.rows(content, file, run.run_id)
        insert_rows(con, "fixed_asset_lines", values, fixed_assets.COLUMNS)
        return fixed_assets.summary(con, file)
    if kind == "registers":
        engagement, cal = when
        lines = registers.load(run, company, con, content, file, masker, engagement, cal)
        swaps = hygiene.date_swaps(content.lines, file["file_name"], engagement, cal)
        where = f"file_id = ? AND check_name = '{hygiene.DATE_SWAP}'"
        record(run, company, con, swaps, where, [file["file_id"]], file["file_id"])
        lines.extend(hygiene.date_swap_line(swaps, company))
        added = customers.sync(con, run.run_id)
        if added:
            lines.append(
                f"{added} new customers waiting for a sector (`fin map customers {company}`)"
            )
        if added := product_classes.sync(con, run.run_id):
            lines.append(
                f"{added} new products waiting for a revenue class (`fin map products {company}`)"
            )
        return lines
    return _load_lv(run, company, con, content, file, tb)


def stub_note(period: str, start: date, end: date, engagement: dict[str, Any]) -> str:
    """How an unaudited file relates to the stub: it is the stub when its dates lie within the
    stub's, else (a register with lines before or after it) it reaches into the stub."""
    if engagement["stub_start"] <= start and end <= engagement["stub_end"]:
        return f"{period} is the stub"
    return f"reaches into the stub {engagement['stub']}"


def ingest_source(
    run: Run,
    config: Config,
    company: str,
    path: Path,
    kind: str,
    profile: Choice,
    *,
    given: GivenUnit | None = None,
    dry: bool = False,
    swap: bool = False,
) -> Loaded:
    """Load one source file (see the module docstring); `dry`: roll it back and return the
    preview; `swap`: the user says its dates are day/month swapped (`fin.extract.date_swap`).
    Raises E101-E105, E107, E803, E807, E808."""
    name = path.name
    sha256 = sha256_of(path)
    db = company_db_path(run.root, company)
    with (
        connect(db, write=True) as con,
        run.holding(keep=not dry),
        scoped(con, dry),
        collecting(keep_cells=kind in UNMASKED) as notes,
    ):
        engagement = require_open(con, company)
        refuse_duplicate(con, engagement, name, sha256, again=given is not None or swap)
        masker = Masker(con, run.run_id)
        cal = periods.read(con, config.fiscal_year_start_month)
        unit = (run.root, given, company)
        content, found, headers, said = _read_source(
            path, kind, profile, engagement, cal, unit, swap
        )
        conflicts = period_conflicts.for_source(run, con, cal, name)
        period, basis, start, end, read = found
        kind = gst.stored_kind(kind, content)
        tb = _tb_ledgers(con, engagement["engagement_id"], period)
        archive = (archive_target if dry else archive_copy)(run, company, path, sha256)
        file = add_file(
            run,
            con,
            engagement,
            (kind, name, sha256, archive),
            (period, basis, start, end, read),
        )
        masker.file_id = file["file_id"]
        lines = _load_source(
            run, company, con, kind, content, file, (tb, masker), (engagement, cal)
        )
        if kind in ("trial_balance", "ledger_vouchers"):
            mask_ledgers(con, masker)
        lines += [*said, *record_unread(run, company, con, notes, file)]
        record(run, company, con, conflicts, "file_id = ? AND check_name = ?",
               [file["file_id"], period_conflicts.CHECK], file["file_id"])  # fmt: skip
        lines += [f"{c['code']} {c['message']}" for c in conflicts]
        where = f"other_sha256 = ? AND check_name = '{NO_PROFILE}'"
        record(run, company, con, [], where, [sha256])
        replaced, asked = settle(run, company, con, file)
        lines += asked
        lines += cross_checks(run, company, con, file)
        if dry:
            shown = preview.collect(con, file, read, headers, lines)
    if dry:
        return Loaded(file["file_id"], period, lines, shown)
    remember(run.root, run.run_id, read.profile)
    head = head_line(file, company, f"{kind} {period}, profile {read.profile.name}")
    if basis == "unaudited":
        head += f"; {stub_note(period, start, end, engagement)}: {UNAUDITED}"
    if replaced:
        head += f"; supersedes file_id {', '.join(map(str, replaced))}"
    return log_load(run, company, file, [head, *lines], archive)

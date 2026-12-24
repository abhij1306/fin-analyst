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
   its stub (basis unaudited: unaudited management accounts) (E808); an export that states only its
   last day covers the one that ends on it. A payroll snapshot has one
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
   earlier file of the same kind and period superseded (and its findings), as is an earlier reading
   of the same bytes with another profile; registers and GST
   months load beside the earlier ones (`fin.diligence.overlap`). A trial balance adds its
   new ledgers to `ledger_accounts` as pending (`fin.diligence.ledgers`). A file with open
   `not_read` or `source_overlap` findings is held instead, superseding nothing until they
   are accepted
   (`fin.diligence.loading.settle`). Any error rolls it back. A workbook with a sheet per year, or
   with several GST returns, is one such load for each.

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

from collections.abc import Iterator
from dataclasses import dataclass, replace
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
    books_load,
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
from fin.extract.ledger import NOTHING_GIVEN, Given, Table, read_tables
from fin.extract.periods import define_year
from fin.extract.profile_store import Choice, remember
from fin.extract.profiles import Profile
from fin.extract.registers import read_registers
from fin.fdd import gst, gstr2b
from fin.findings import record
from fin.ingest import sha256_of
from fin.ingest_read import GivenUnit
from fin.intake.store import date_told, keep_date
from fin.paths import company_db_path
from fin.periods import Calendar, month_end, months_between
from fin.plain.load import NO_PROFILE, UNMASKED
from fin.unread import collecting


@dataclass(frozen=True)
class Part:
    """What one load of a file stores: the register or table read, what it covers (period, basis,
    first and last date, the profile and unit read), its column headers and what its reading left
    out."""

    content: Any
    covers: tuple[str, str, date, date, Read]
    headers: preview.Headers
    said: list[str]


@dataclass(frozen=True)
class Told:
    """How the user asks a file to be read: the profile (a name or a draft, None: the best), what
    the file does not state, and whether its dates are swapped (`fin.extract.date_swap`)."""

    profile: Choice = None
    given: Given = NOTHING_GIVEN
    swap: bool = False

    @property
    def again(self) -> bool:
        """Whether a copy loaded before may be read again: another reading is asked for."""
        return self.profile is not None or self.answered

    @property
    def answered(self) -> bool:
        """Whether the user answered something the file does not state."""
        return self.swap or self.given != NOTHING_GIVEN


def _covered(table: Table, engagement: dict[str, Any], cal: Calendar) -> tuple[date, date]:
    """The dates a table covers: a file that states only its last day covers the period of the
    engagement that ends on it."""
    start, end = table.start, table.end
    if start != end:
        return start, end
    if engagement.get("stub") and end == engagement["stub_end"]:
        return engagement["stub_start"], end
    year = cal.year_of(end)
    return (year.start, end) if year is not None and year.end == end else (start, end)


def _return_period(
    span: tuple[date, date], engagement: dict[str, Any], cal: Calendar
) -> str | None:
    """The engagement period that holds both days of a GST return, else None."""
    first, last = (period_on(day, engagement, cal) for day in span)
    return first if first == last else None


def _outside(
    name: str, span: tuple[date, date], period: str | None, engagement: dict[str, Any]
) -> SourcePeriodInvalid:
    """E808 for an export whose dates are no period of the engagement."""
    start, end = span
    what = f"the fiscal year {period}" if period else "not a full fiscal year"
    scope = ", ".join(engagement["periods"].split(","))
    if stub := engagement.get("stub"):
        scope += (
            f"; stub {stub}, {engagement['stub_start'].isoformat()} to "
            f"{engagement['stub_end'].isoformat()}"
        )
    return SourcePeriodInvalid(
        f"{name}: its header gives {start.isoformat()} to {end.isoformat()} ({what}), which is "
        f"not a period of the open engagement ({scope}). Nothing loaded"
    )


def period_of_file(
    span: tuple[date, date], engagement: dict[str, Any], cal: Calendar, name: str, kind: str = ""
) -> tuple[str, str]:
    """(the engagement period the export covers, its basis): an annual period in scope ('audited')
    or the stub ('unaudited'). An export of twelve months or more that is no year of the calendar
    defines one in `cal` (`fin.periods`: a long first year, a change of year end; a defined year it
    overlaps gives way there, and the load holds the file, `fin.period_conflicts`). E808 unless it
    is a year in scope or exactly the stub, or, for a GST return, whole months of one of them."""
    start, end = span
    stub = engagement.get("stub")
    if stub and (start, end) == (engagement["stub_start"], engagement["stub_end"]):
        return stub, "unaudited"
    year = cal.find(start, end)
    whole = start.day == 1 and end == month_end(end)
    if (year is None or year.kind != "year") and whole and months_between(start, end) >= 12:
        year = define_year(cal, (start, end), name, SourcePeriodInvalid)
    period = year.label if year is not None and year.kind == "year" else None
    if period is None and kind == "gst" and whole:
        period = _return_period(span, engagement, cal)
        if period is not None and period == stub:
            return period, "unaudited"
    if period is not None and period in engagement["periods"].split(","):
        return period, "audited"
    raise _outside(name, span, period, engagement)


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
    return payroll.summary(con, company, file, masker, table.profile.columns)


def _parts(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    told: Told,
    when: tuple[dict[str, Any], Calendar],
) -> Iterator[Part]:
    """The file's register, or its tables: one for each period or GST return it holds
    (`fin.extract.ledger.read_tables`). `when`: (engagement, calendar)."""
    name, root, (engagement, cal), swap = path.name, run.root, when, told.swap
    if kind == "registers":
        reg = read_registers(path, told.profile, root=root, given=told.given, company=company)
        said = [
            line
            for rows in reg.rows.values()
            for line in date_swap.settle(rows, kind, reg.profile, name, swap=swap)
        ]
        parsed = registers.parse(reg, name)
        covers = registers.file_period(parsed.lines, engagement, cal)
        read = Read(reg.profile, reg.unit_from)
        yield Part(parsed, (*covers, read), reg.headers, [*reg.said, *said])
        return
    for table in read_tables(
        path, kind, told.profile, root=root, given=told.given, company=company
    ):
        said = date_swap.settle(table.rows, kind, table.profile, name, swap=swap)
        span = table.start, table.end
        if kind in ("payroll", "orderbook"):
            period, basis = payroll.snapshot_period(table, engagement, cal, name)
        else:
            span = _covered(table, engagement, cal)
            period, basis = period_of_file(span, engagement, cal, name, kind)
        read = Read(table.profile, table.unit_from)
        yield Part(table, (period, basis, *span, read), table.headers, [*table.said, *said])


def _waiting(added: int, what: str, command: str) -> list[str]:
    """The line that says how many new names wait for the user's mapping; none when none do."""
    return [f"{added} new {what} (`fin map {command}`)"] if added else []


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
        lines = books_load.load_tb(run, company, con, content, file)
        added = ledgers.sync(con, run.run_id)
        return lines + _waiting(added, "ledgers waiting for an account", f"ledgers {company}")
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
        added = stock_groups.sync(con, run.run_id)
        return lines + _waiting(added, "stock groups waiting for a class", f"stock {company}")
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
        lines += _waiting(added, "customers waiting for a sector", f"customers {company}")
        added = product_classes.sync(con, run.run_id)
        lines += _waiting(added, "products waiting for a revenue class", f"products {company}")
        return lines
    return books_load.load_lv(run, company, con, content, file, tb)


def stub_note(period: str, start: date, end: date, engagement: dict[str, Any]) -> str:
    """How an unaudited file relates to the stub: it is the stub when its dates lie within the
    stub's, else (a register with lines before or after it) it reaches into the stub."""
    if engagement["stub_start"] <= start and end <= engagement["stub_end"]:
        return f"{period} is the stub"
    return f"reaches into the stub {engagement['stub']}"


def _load_part(
    run: Run,
    company: str,
    con: duckdb.DuckDBPyConnection,
    source: tuple[Path, str, str],
    part: Part,
    when: tuple[dict[str, Any], Calendar],
    told: Told,
    notes: list[dict[str, Any]],
    dry: bool,
) -> Loaded:
    """Store one part of the file (`source`: its path, sha256 and kind) in the caller's
    transaction. `notes`: what was not read of it so far (`fin.unread`), and while it loads."""
    (path, sha256, asked_kind), (engagement, cal) = source, when
    name, (period, basis, start, end, read) = path.name, part.covers
    kind = gst.stored_kind(asked_kind, part.content)
    refuse_duplicate(
        con, engagement, name, sha256, again=told.answered,
        read=(kind, read.profile.sha256, run.run_id),
    )  # fmt: skip
    conflicts = period_conflicts.for_source(run, con, cal, name)
    cal.defined, cal.added = [*cal.defined, *cal.added], []
    tb = books_load.tb_ledgers(con, engagement["engagement_id"], period)
    archive = (archive_target if dry else archive_copy)(run, company, path, sha256)
    file = add_file(
        run, con, engagement, (kind, name, sha256, archive), (period, basis, start, end, read)
    )
    masker = Masker(con, run.run_id)
    masker.file_id = file["file_id"]
    lines = _load_source(run, company, con, kind, part.content, file, (tb, masker), when)
    if kind in ("trial_balance", "ledger_vouchers"):
        mask_ledgers(con, masker)
    lines += [*part.said, *record_unread(run, company, con, notes, file)]
    record(run, company, con, conflicts, "file_id = ? AND check_name = ?",
           [file["file_id"], period_conflicts.CHECK], file["file_id"])  # fmt: skip
    lines += [f"{c['code']} {c['message']}" for c in conflicts]
    replaced, asked = settle(run, company, con, file)
    lines += asked
    lines += cross_checks(run, company, con, file)
    if dry:
        shown = preview.collect(con, file, read, part.headers, lines)
        return Loaded(file["file_id"], period, lines, shown)
    head = head_line(file, company, f"{kind} {period}, profile {read.profile.name}")
    if basis == "unaudited":
        head += f"; {stub_note(period, start, end, engagement)}: {UNAUDITED}"
    if replaced:
        head += f"; supersedes file_id {', '.join(map(str, replaced))}"
    return log_load(run, company, file, [head, *lines], archive)


def _together(loads: list[Loaded]) -> Loaded:
    """The loads of one file as one: the last, with every load's lines and previews, held when one
    of them is."""
    if len(loads) == 1:
        return loads[0]
    lines = [line for load in loads for line in load.lines]
    previews = [load.preview for load in loads if load.preview is not None]
    shown = {**previews[0], "more": previews[1:]} if previews else None
    return replace(loads[-1], lines=lines, preview=shown, held=any(load.held for load in loads))


def ingest_source(
    run: Run,
    config: Config,
    company: str,
    path: Path,
    kind: str,
    profile: Choice,
    *,
    given: GivenUnit | None = None,
    as_on: date | None = None,
    dry: bool = False,
    swap: bool = False,
) -> Loaded:
    """Load one source file (see the module docstring), as many loads as it has periods or GST
    returns; `as_on`: the date the user says it is as on, when it states none (kept for later
    loads); `dry`: roll it back and return the preview; `swap`: the user says its dates are
    day/month swapped (`fin.extract.date_swap`). Raises E101-E105, E107, E803, E807, E808."""
    sha256, told = sha256_of(path), Told(profile, Given(given, as_on), swap)
    read: list[Profile] = []
    loads: list[Loaded] = []
    with (
        connect(company_db_path(run.root, company), write=True) as con,
        run.holding(keep=not dry),
        scoped(con, dry),
        collecting(keep_cells=kind in UNMASKED) as notes,
    ):
        engagement = require_open(con, company)
        refuse_duplicate(con, engagement, path.name, sha256, again=told.again)
        when = engagement, periods.read(con, config.fiscal_year_start_month)
        if as_on is not None:
            keep_date(con, sha256, as_on, run.run_id)
        dated = replace(told, given=Given(given, as_on or date_told(con, sha256)))
        for part in _parts(run, company, path, kind, dated, when):
            source = path, sha256, kind
            loads.append(_load_part(run, company, con, source, part, when, told, notes, dry))
            read.append(part.covers[-1].profile)
            notes.clear()
        where = f"other_sha256 = ? AND check_name = '{NO_PROFILE}'"
        record(run, company, con, [], where, [sha256])
    for used in () if dry else read:
        remember(run.root, run.run_id, used)
    return _together(loads)

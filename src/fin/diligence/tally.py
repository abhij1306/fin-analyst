"""What the rows of a Tally Trial Balance or Ledger Vouchers export mean (docs/product.md D2).

The rows come from `fin.extract.ledger.read_table`, read with a column profile; everything
layout-specific is in the profile.

- Trial balance: a bold row is a group (its closing balance is the group total), any other row a
  ledger. Nesting comes from the name cell's indent (profile `level = "indent"`): a row sits in the
  nearest group above it with a smaller indent. Names are stored as filed (party ledgers too:
  docs/decisions/README.md, "Masking"). A TB with group rows only (Tally's Condensed mode) loads
  its groups, with a finding asking for the Detailed export; one with no bold row, unless its
  printed total is the sum of its rows, has a finding too (an export that lost its formatting would
  count each group's total as a ledger). A single closing column (`balance`) is a debit or a credit
  by the figure's Dr or Cr (`fin.extract.ledger.signed`). A group whose net balance (debit -
  credit) is not the net of the ledgers under it is a finding; the rows stay as filed.
  Of an export with group columns (`group`, `sub_group`) every row is a ledger of the group it
  names.
- Ledger Vouchers (a flat export or a Day Book: `fin.diligence.vouchers`): a row with no date
  whose block field holds text and which has no amounts starts a
  ledger block (the ledger name, after `block_prefix`); each dated row below is a voucher line of
  that ledger. An export of one ledger names it above the column header instead. Opening and
  closing balance rows (Tally dates the opening one) and totals are not voucher lines. The
  printed opening and closing balance rows the profile names are read only to check the block: a
  closing that is not the opening plus the block's voucher lines is a finding; the rows stay as
  filed. Ledgers and particulars are stored as filed.

A row fin cannot read (an amount that is not a number; a voucher line with no date in the profile's
format or before any ledger name) is left out, and a TB or Ledger Vouchers with no ledger or
voucher line loads empty: each is a finding (`fin.unread`), never a refusal.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fin.extract.ledger import SheetRow, Table, amount, signed
from fin.extract.profiles import Profile, norm
from fin.extract.source_period import parse_date
from fin.unread import Unreadable, keep_out, no_rows, note

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class TbRow:
    sheet: str
    row: int
    row_type: str
    name: str
    group: int | None
    debit: Decimal
    credit: Decimal
    filed_group: str = ""
    filed_parent: str = ""

    @property
    def net(self) -> Decimal:
        return self.debit - self.credit


def text_of(value: Any) -> str:
    """A cell as text: an integral number without '.0', spaces collapsed; '' for blank."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value).split())


def _level(r: SheetRow, profile: Profile) -> float:
    """A row's nesting: its name cell's indent, or (level "none") groups above ledgers."""
    if profile.level == "indent":
        return r.indent
    return 0.0 if r.bold else 1.0


def _tb_amounts(r: SheetRow, profile: Profile, file_name: str) -> tuple[Decimal, Decimal] | None:
    """A row's debit and credit; None when one is not a number (left out, a finding)."""
    where = f"{file_name} {r.sheet}!{r.row}"
    read = None
    with keep_out(r.sheet, r.row, r.cells):
        if "balance" in r.cells:
            mark = r.cells.get("balance_dr_cr", r.cells.get("dr_cr"))
            net = signed(r.cells["balance"], profile, where, "dr", mark)
            read = max(net, ZERO), max(-net, ZERO)
        else:
            read = (
                amount(r.cells.get("debit"), profile, where, "dr"),
                amount(r.cells.get("credit"), profile, where, "cr"),
            )
    return read


def _filed_groups(r: SheetRow) -> tuple[str, str]:
    """(group, parent group) a row names in its own columns: the sub-group and the group over it,
    or the one it has."""
    group, sub = (text_of(r.cells.get(f)) for f in ("group", "sub_group"))
    return (sub, group if group != sub else "") if sub else (group, "")


def _note_tb_shape(
    rows: list[TbRow], file_name: str, total: tuple[Decimal, Decimal] | None
) -> None:
    """Note a trial balance of group rows only, with no group row (unless `total`, its printed
    total row, is the sum of its ledgers), or with no row at all (each a finding)."""
    sums = sum((r.debit for r in rows), ZERO), sum((r.credit for r in rows), ZERO)
    grouped = any(row.row_type == "group" or row.filed_group for row in rows)
    if rows and not grouped and total != sums:
        note(
            file_name,
            "no_groups",
            f"{file_name}: no row is bold, so every row is loaded as a ledger, and no printed "
            "total is their sum. If the export lost its formatting, its group totals are counted "
            "as ledgers too: ask for it again as .xlsx from Tally. If it lists ledgers only, "
            "accept this",
        )
    if rows and not any(row.row_type == "ledger" for row in rows):
        note(
            file_name,
            "groups_only",
            f"{file_name}: the trial balance has group rows only (Tally's Condensed mode); its "
            "groups are loaded. Ask for the export in Detailed mode (with ledgers)",
        )
    if not rows:
        no_rows(file_name, "ledger or group row")


def trial_balance_rows(table: Table, file_name: str) -> list[TbRow]:
    """The group and ledger rows, in order; a row with an amount that is not a number is left out,
    and group rows only are noted (each a finding)."""
    profile = table.profile
    rows: list[TbRow] = []
    stack: list[tuple[float, int]] = []
    total = None
    in_columns = bool({"group", "sub_group"} & set(profile.columns.values()))
    for r in table.rows:
        name = text_of(r.cells.get("name"))
        if norm(name) in profile.skip:
            total = _tb_amounts(r, profile, file_name)
        if not name or norm(name) in profile.skip:
            continue
        read = _tb_amounts(r, profile, file_name)
        if read is None:
            continue
        debit, credit = read
        if in_columns:
            named = _filed_groups(r)
            rows.append(TbRow(r.sheet, r.row, "ledger", name, None, debit, credit, *named))
            continue
        level = _level(r, profile)
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent = stack[-1][1] if stack else None
        rows.append(
            TbRow(r.sheet, r.row, "group" if r.bold else "ledger", name, parent, debit, credit)
        )
        if r.bold:
            stack.append((level, len(rows) - 1))
    _note_tb_shape(rows, file_name, total)
    if "balance" in profile.columns.values() and rows and not any(r.credit for r in rows):
        note(
            file_name,
            "no_credit",
            f"{file_name}: its closing column marks no figure Cr (as text, in the cell's format "
            "or by a minus), so every balance is loaded as a debit",
        )
    return rows


def ancestors(rows: list[TbRow], index: int) -> list[int]:
    """The groups a row sits in, nearest first."""
    out, group = [], rows[index].group
    while group is not None:
        out.append(group)
        group = rows[group].group
    return out


def group_sum_findings(
    rows: list[TbRow], names: list[str], file_name: str, period: str
) -> list[dict[str, Any]]:
    """A finding (columns of the `findings` table) for each group whose net balance is not the net
    of the ledgers under it. `names`: the rows' names."""
    sums: dict[int, Decimal] = {
        i: Decimal("0.00") for i, r in enumerate(rows) if r.row_type == "group"
    }
    counts = dict.fromkeys(sums, 0)
    for i, r in enumerate(rows):
        if r.row_type == "ledger":
            for g in ancestors(rows, i):
                sums[g] += r.net
                counts[g] += 1
    out = []
    for g, total in sums.items():
        group = rows[g]
        if total == group.net or not any(counts.values()):
            continue
        out.append(
            {
                "file_name": file_name,
                "check_name": "tb_group_sum",
                "finding": "group_not_sum_of_ledgers",
                "statement": "trial_balance",
                "period": period,
                "label": names[g],
                "fin_value": group.net,
                "other_value": total,
                "difference": total - group.net,
                "fin_source": f"{group.sheet}!{group.row}",
                "other_source": f"sum of the {counts[g]} ledgers under it",
                "message": (
                    f"trial balance {period}: group {names[g]!r} net closing balance (debit - "
                    f"credit) is not the net of the {counts[g]} ledgers under it; rows kept as "
                    "filed"
                ),
            }
        )
    return out


@dataclass(frozen=True)
class Entry:
    sheet: str
    row: int
    ledger: str
    date: Any
    particulars: str
    voucher_type: str
    voucher_no: str
    debit: Decimal
    credit: Decimal
    narration: str = ""
    reference: str = ""


def _block_name(r: SheetRow, table: Table) -> str | None:
    """The ledger name a block-header row gives, else None."""
    profile = table.profile
    text = text_of(r.cells.get(profile.block))
    if not text or norm(text) in profile.skip or r.cells.get("debit") or r.cells.get("credit"):
        return None
    if profile.period is not None and profile.period.fullmatch(text):
        return None
    prefix = profile.block_prefix
    if prefix and text.casefold().startswith(prefix.casefold()):
        text = text[len(prefix) :].strip()
    return text or None


def _named_above(table: Table, sheet: str) -> str | None:
    """The ledger the lines above the sheet's column header name (after `block_prefix`)."""
    profile = table.profile
    prefix = profile.block_prefix.casefold()
    for line in table.above.get(sheet, ()) if prefix else ():
        text = profile.period.sub("", line).strip() if profile.period is not None else line
        if text.casefold().startswith(prefix):
            return text[len(prefix) :].strip() or None
    return None


def is_skipped(r: SheetRow, profile: Profile) -> bool:
    """A row one of whose cells the profile skips."""
    return r.is_named(profile.skip) or any(
        norm(text_of(v)) in profile.skip for v in r.cells.values()
    )


@dataclass
class Block:
    sheet: str
    row: int
    ledger: str
    opening: Decimal | None = None
    closing: Decimal | None = None
    closing_row: int | None = None
    moved: Decimal = ZERO
    lines: int = 0


def _printed(r: SheetRow, table: Table, block: Block | None, where: str) -> bool:
    """Record a block's printed opening or closing balance row (debit - credit; blank amounts
    are a nil balance). True when the row is one."""
    profile = table.profile
    names = {norm(text_of(v)) for v in r.cells.values()}
    is_opening = bool(profile.opening) and profile.opening in names
    is_closing = bool(profile.closing) and profile.closing in names
    if block is None or not (is_opening or is_closing):
        return False
    balance = None
    with keep_out(r.sheet, r.row, r.cells):
        balance = amount(r.cells.get("debit"), profile, where, "dr") - amount(
            r.cells.get("credit"), profile, where, "cr"
        )
    if is_opening:
        block.opening = balance
    else:
        block.closing, block.closing_row = balance, r.row
    return True


def undated_amount(r: SheetRow, profile: Profile, where: str) -> bool:
    """Whether an undated row has an amount: it is then left out (noted: a date in another format
    would otherwise drop the line)."""
    if not any(text_of(r.cells.get(field)) for field in ("debit", "credit")):
        return False
    with keep_out(r.sheet, r.row, r.cells):
        raise Unreadable(
            f"{where}: a row with amounts but no date in the profile's date format "
            f"({profile.formats}, profile {profile.name}). If it is not a voucher line, add "
            "its name to [rows] skip in the profile"
        )
    return True


def _undated_row(r: SheetRow, table: Table, blocks: list[Block], where: str) -> str | None:
    """An undated row: a block header (a new block; its ledger name is returned), or nothing
    (`undated_amount`)."""
    if undated_amount(r, table.profile, where):
        return None
    name = _block_name(r, table)
    if name:
        blocks.append(Block(r.sheet, r.row, name))
    return name


def ledger_entries(table: Table, file_name: str) -> tuple[list[Entry], list[Block]]:
    """The voucher lines, each with the ledger of the block it is in, and every ledger block the
    export has, with or without voucher lines (a ledger with only an opening balance), with its
    printed opening and closing balance when the profile names those rows. A row with a bad
    amount, a voucher line before any ledger name, or a row with amounts but no date that is not
    a `skip` row is left out, and no voucher line at all is noted (each a finding)."""
    profile = table.profile
    ledger: str | None = None
    out = []
    blocks: list[Block] = []
    sheet = None
    for r in table.rows:
        where = f"{file_name} {r.sheet}!{r.row}"
        if r.sheet != sheet:
            sheet = r.sheet
            if named := _named_above(table, sheet):
                ledger = named
                blocks.append(Block(sheet, r.row - 1, named))
        if _printed(r, table, blocks[-1] if blocks else None, where) or is_skipped(r, profile):
            continue
        when = parse_date(r.cells.get("date"), profile, where)
        if when is None:
            ledger = _undated_row(r, table, blocks, where) or ledger
            continue
        with keep_out(r.sheet, r.row, r.cells):
            if ledger is None:
                raise Unreadable(f"{where}: a voucher line before any ledger name")
            entry = Entry(
                r.sheet,
                r.row,
                ledger,
                when,
                text_of(r.cells.get("particulars")),
                text_of(r.cells.get("voucher_type")),
                text_of(r.cells.get("voucher_no")),
                amount(r.cells.get("debit"), profile, where, "dr"),
                amount(r.cells.get("credit"), profile, where, "cr"),
                text_of(r.cells.get("narration")),
                text_of(r.cells.get("reference")),
            )
            out.append(entry)
            if blocks:
                blocks[-1].moved += entry.debit - entry.credit
                blocks[-1].lines += 1
    if not out:
        no_rows(file_name, "voucher line (a dated row)")
    return out, blocks


def block_sum_findings(blocks: list[Block], file_name: str, period: str) -> list[dict[str, Any]]:
    """A finding (columns of the `findings` table) for each ledger block whose printed closing
    balance is not its printed opening plus its voucher lines (debit - credit). A block without
    both printed rows is not checked: nothing is assumed for the row that is not there."""
    out = []
    for b in blocks:
        if b.opening is None or b.closing is None:
            continue
        expected = b.opening + b.moved
        if expected == b.closing:
            continue
        out.append(
            {
                "file_name": file_name,
                "check_name": "ledger_block_sum",
                "finding": "block_not_sum_of_vouchers",
                "statement": "ledger_vouchers",
                "period": period,
                "label": b.ledger,
                "fin_value": b.closing,
                "other_value": expected,
                "difference": expected - b.closing,
                "fin_source": f"{b.sheet}!{b.closing_row}",
                "other_source": f"printed opening plus the {b.lines} voucher lines under "
                f"{b.sheet}!{b.row}",
                "message": (
                    f"ledger vouchers {period}: ledger {b.ledger!r} printed closing balance "
                    "(debit - credit) is not its printed opening plus its voucher lines; rows "
                    "kept as filed"
                ),
            }
        )
    return out

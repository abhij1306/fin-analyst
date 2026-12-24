"""Bank statements, Excel and PDF (docs/product.md D3): `fin ingest <co> <file> --kind bank`.

A bank column profile (`templates/profiles/bank_*.toml`: ICICI, SBI, Axis; INR and USD accounts)
says how to read one bank's layout. An Excel statement is read by `fin.extract.ledger.read_table`;
a PDF by the PDF add-on the user chose (`fin.diligence.bank_pdf`). Both end as a `Raw` (the rows
with their sheet or page and row, and the header and summary text lines), which `read_statement`
turns into a `Statement`: the account, currency, period, opening and closing balance (from the
header lines, else the first row's balance minus its movement and the last row's balance) and the
transaction lines.

The statement is checked, never fixed:

- its bank is the one its lines name (`bank_named`), else the profile's: one layout may be several
  banks';
- the balance of an overdraft or loan printed as the amount owed is stored as negative, and the
  load says so: the statement ties only read that way (`_owed`);
- it ties when opening + credits - debits = closing; when it does not, that is a finding
  (`bank_tie`) the user decides on, and G1 stays open until they do;
- a statement that has a loaded one's transactions again is held until the user says which counts
  (`fin.diligence.overlap`); statements of one account whose periods overlap, or whose balances
  do not join (a statement's opening is not the previous one's closing), are findings
  (`fin.diligence.bank_checks`).

`ingest_bank` checks the engagement and the file first (before any PDF page is sent to a parser),
reads the file, then in ONE transaction adds the `source_files` row (the engagement periods its
dates fall in: `FY25`, or `FY25-FY26` for a statement across a year end; E808 when none of its
dates is in the engagement), the `bank_statements` row, the `bank_lines` (remarks and reference as
filed; a line's period is read from its date when it is used, `fin.reconcile.bank_lines`) and the
findings. Raises E101-E105, E206, E803, E807, E808, E816, E818.

Nothing the company filed is refused (`fin.unread`): a row whose amount is not a number is left
out, a header with no account number loads under the account "not stated in <file>", a balance
neither the header nor the rows give is taken from the other balance and the rows (or 0 when
neither is given; `ties` is NULL, not checked, until the user accepts that finding, which sets it:
`fin.diligence.loading.release`), and a workbook whose
sheets each hold a table loads them all: each is a finding on the file, which holds it
(`fin.diligence.loading.hold`) until the user accepts it.

The account number is masked in that transaction (`mask_statement`, `fin.diligence.bank_mask`):
`bank_statements`, `bank_lines`, findings and the summary carry its token (`ACCT-0001`), and
every known account number in remarks and reference, of this file and those loaded before (in
`bank_lines` and in the saved parses of the company's PDFs), is replaced by its token.
"""

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin import periods
from fin.audit.errors import LayoutUnknown, SourcePeriodInvalid
from fin.audit.logger import Run
from fin.config import Config
from fin.db.conn import connect, scoped
from fin.db.rows import insert_rows
from fin.diligence import bank_pdf, preview
from fin.diligence.bank_mask import hide_numbers, mask_name, mask_text, remask_lines, remask_parses
from fin.diligence.bank_raw import Raw, RawRow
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
from fin.diligence.mask import ACCOUNT, Masker
from fin.diligence.stub import UNAUDITED
from fin.extract import date_swap
from fin.extract.header_names import forms, header_names
from fin.extract.ledger import amount, cell_text, parse_date, read_table, signed
from fin.extract.profile_store import Choice, remember
from fin.extract.profiles import Profile
from fin.extract.units import source_figure, to_rupees
from fin.findings import record
from fin.ingest import sha256_of
from fin.paths import company_db_path
from fin.periods import Calendar
from fin.unread import collecting, keep_out, left_out, no_rows, note

KIND = "bank"
NO_BANK = "Bank not stated"
BANK_NAME = re.compile(
    r"(?P<value>(?:[A-Z&][\w&.'-]*\s+){1,4}(?:Bank|BANK)(?:\s+(?:of|OF)\s+[A-Z]\w+)?"
    r"|(?:Bank|BANK)\s+(?:of|OF)\s+[A-Z]\w+)\b"
    r"(?i:(?!\s+(?:statement|account|a/c|book|balance|charges|reconciliation)\b))"
)
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class BankLine:
    row: RawRow
    date: date
    remarks: str
    reference: str
    debit: Decimal
    credit: Decimal
    balance: Decimal | None


@dataclass(frozen=True)
class Statement:
    profile: Profile
    bank: str
    account: str
    currency: str
    start: date
    end: date
    opening: Decimal
    opening_from: str
    closing: Decimal
    closing_from: str
    lines: list[BankLine]
    owed: bool = False

    @property
    def debits(self) -> Decimal:
        return sum((x.debit for x in self.lines), Decimal("0.00"))

    @property
    def credits(self) -> Decimal:
        return sum((x.credit for x in self.lines), Decimal("0.00"))

    @property
    def computed_closing(self) -> Decimal:
        return self.opening + self.credits - self.debits

    @property
    def ties(self) -> bool | None:
        """None (not checked) when fin derived a balance: it would tie by construction."""
        if "derived" in (self.opening_from, self.closing_from):
            return None
        return self.computed_closing == self.closing

    @property
    def label(self) -> str:
        return f"{self.bank} {self.account} {self.currency}"


def _find(pattern: re.Pattern[str] | None, lines: list[str]) -> str | None:
    """The `value` group of the first line the pattern matches."""
    if pattern is None:
        return None
    return next((m["value"] for line in lines if (m := pattern.search(line))), None)


def bank_named(lines: list[str], profile: Profile) -> str:
    """The bank the lines name at their start ("Example Bank - Statement of account"), unless it
    is the profile's (by name or initials: SBI) or they name none; `NO_BANK` when neither does."""
    known = profile.bank.casefold()
    if known and any(known in line.casefold() for line in lines):
        return profile.bank
    named = next((m["value"] for line in lines if (m := BANK_NAME.match(line))), None)
    initials = "".join(w[0] for w in (named or "").split() if w.lower() not in ("of", "the"))
    if named is None or initials.casefold() == known:
        return profile.bank or NO_BANK
    return named


def _money(text: str) -> Decimal:
    found = source_figure(text)
    assert found is not None
    figure, side = found
    return to_rupees(-figure if side == "dr" else figure, 1)


def _movement(cells: dict[str, Any], profile: Profile, where: str) -> tuple[Decimal, Decimal]:
    """A line's debit and credit: its two columns, or its one amount and that amount's side."""
    if "amount" in cells:
        mark = cell_text(cells["dr_cr"]) if "dr_cr" in cells else None
        net = signed(cells["amount"], profile, where, "cr", mark)
        return max(-net, ZERO), max(net, ZERO)
    return (
        amount(cells.get("debit"), profile, where, "dr"),
        amount(cells.get("credit"), profile, where, "cr"),
    )


def _moves(cells: dict[str, Any]) -> bool:
    """Whether a row has a figure as its debit, credit or amount (not a rule or a heading)."""
    return any(re.search(r"\d", cell_text(cells.get(k))) for k in ("debit", "credit", "amount"))


def _prints_totals(cells: dict[str, Any], out: list[BankLine]) -> bool:
    """Whether an undated row is the statement's summary: its debit and credit are the totals of
    the lines above it."""
    said = [source_figure(cell_text(cells.get(k))) for k in ("debit", "credit")]
    totals = [sum(x.debit for x in out), sum(x.credit for x in out)]
    return bool(out) and [figure and figure[0] for figure in said] == totals


def _read_lines(raw: Raw, name: str) -> tuple[list[BankLine], list[str]]:
    """(the transaction lines, the header lines plus the text of each undated row)."""
    profile, lines, out = raw.profile, list(raw.lines), []
    for r in raw.rows:
        where = f"{name} {r.sheet}!{r.row}"
        when = parse_date(r.cells.get("date"), profile, where)
        if when is None and _moves(r.cells) and not _prints_totals(r.cells, out):
            left_out(
                r.sheet or f"page {r.page}",
                r.row,
                f"{where}: a row with a debit or credit but no date in the profile's date format "
                f"({profile.formats}, profile {profile.name})",
            )
            continue
        if when is None:
            text = " ".join(t for v in r.cells.values() if (t := cell_text(v)))
            lines.extend([text] if text else [])
            continue
        balance = r.cells.get("balance")
        blank, mark = balance is None or not cell_text(balance), r.cells.get("balance_dr_cr")
        with keep_out(r.sheet or f"page {r.page}", r.row, r.cells):
            out.append(
                BankLine(
                    r,
                    when,
                    cell_text(r.cells.get("remarks")),
                    cell_text(r.cells.get("reference")),
                    *_movement(r.cells, profile, where),
                    None if blank else signed(balance, profile, where, "cr", mark),
                )
            )
    return out, lines


Balances = tuple[Decimal, str, Decimal, str]


def _ties(out: list[BankLine], found: Balances) -> bool:
    return found[0] + sum((x.credit - x.debit for x in out), ZERO) == found[2]


def _crossed(profile: Profile) -> bool:
    """Whether the profile reads a header fin knows as the other side (a deposit column as the
    debit): its statement would tie as an amount owed too, so it is left not tying."""
    names, other = header_names()[KIND], {"debit": "credit", "credit": "debit"}
    return any(
        form in names[other[f]]
        for h, f in profile.columns.items()
        if f in other
        for form in forms(h)
    )


def _owed(out: list[BankLine], found: Balances) -> tuple[list[BankLine], Balances] | None:
    """The lines and balances with each balance negative, when a statement that does not tie as
    printed ties so: its balance is the amount owed."""
    if len(out) < 2 or "derived" in found or _ties(out, found):
        return None
    lines = [replace(x, balance=None if x.balance is None else -x.balance) for x in out]
    first = min((lines[0], lines[-1]), key=lambda x: x.date)
    opening, opening_from, closing, closing_from = found
    if opening_from == "header":
        opening = -opening
    elif first.balance is not None:
        opening = first.balance - first.credit + first.debit
    turned = opening, opening_from, -closing, closing_from
    return (lines, turned) if _ties(lines, turned) else None


def _edge_balance(header: str | None, row_balance: Decimal | None) -> Decimal | None:
    """An edge's balance: the header's, else the edge row's; None when neither gives one."""
    if header is not None:
        return _money(header)
    return row_balance


def _balances(out: list[BankLine], lines: list[str], name: str, profile: Profile) -> Balances:
    """(opening, from, closing, from): the header's, else the edge row's balance (of a statement
    printed newest first, the last row is the first one); one neither
    gives is the other balance less or plus the rows' movement (0 when both are missing), its
    from 'derived' and noted: the statement is then not checked for a tie."""
    patterns = profile.header
    first, last = (out[0], out[-1]) if out else (None, None)
    if first and last and first.date > last.date:
        first, last = last, first
    derived = (
        None
        if first is None or first.balance is None
        else (first.balance - first.credit + first.debit)
    )
    opening = _edge_balance(_find(patterns.get("opening"), lines), derived)
    closing = _edge_balance(_find(patterns.get("closing"), lines), last and last.balance)
    moved = sum((x.credit - x.debit for x in out), Decimal("0.00"))
    froms = ["header" if _find(patterns.get(e), lines) else "rows" for e in ("opening", "closing")]
    for i, (which, given) in enumerate((("opening", opening), ("closing", closing))):
        if given is None:
            froms[i] = "derived"
            note(
                name,
                f"no_{which}_balance",
                f"{name}: no {which} balance in the header lines (profile {profile.name}, "
                f"[header] {which}) and no balance on the {which} row; taken from the other "
                "balance and the rows (0 when neither is given), so the statement is not checked "
                "for a tie",
            )
    if opening is None:
        opening = Decimal("0.00") if closing is None else closing - moved
    if closing is None:
        closing = opening + moved
    return opening, froms[0], closing, froms[1]


def read_statement(raw: Raw, name: str) -> Statement:
    """The statement a `Raw` holds; what it does not give is noted (see the module docstring)."""
    profile = raw.profile
    out, lines = _read_lines(raw, name)
    if not out:
        no_rows(name, "transaction row (a dated row)")
    patterns = profile.header
    account = _find(patterns["account"], lines)
    if account is None:
        account = f"not stated in {name}"
        note(
            name,
            "no_account",
            f"{name}: no account number in the header lines (profile {profile.name}, [header] "
            f"account = {patterns['account'].pattern!r}); loaded under the account {account!r}",
        )
    currency = (_find(patterns.get("currency"), lines) or profile.currency).upper()
    found = _balances(out, lines, name, profile)
    owed = None if _crossed(profile) else _owed(out, found)
    out, (opening, opening_from, closing, closing_from) = owed or (out, found)
    return Statement(
        profile,
        bank_named(raw.lines, profile),
        account,
        currency,
        raw.start,
        raw.end,
        opening,
        opening_from,
        closing,
        closing_from,
        out,
        owed is not None,
    )


def tie_findings(st: Statement, name: str) -> list[dict[str, Any]]:
    """The `bank_tie` finding (columns of the `findings` table) of a statement that does not tie
    (none for one not checked)."""
    if st.ties is not False:
        return []
    gap = st.computed_closing - st.closing
    return [
        {
            "file_name": name,
            "check_name": "bank_tie",
            "finding": "bank_statement_does_not_tie",
            "statement": "bank",
            "period": f"{st.start.isoformat()} to {st.end.isoformat()}",
            "label": st.label,
            "fin_value": st.computed_closing,
            "other_value": st.closing,
            "difference": gap,
            "fin_source": f"opening ({st.opening_from}) + credits - debits, {len(st.lines)} lines",
            "other_source": f"closing balance ({st.closing_from})",
            "message": (
                f"bank statement {st.label} {st.start} to {st.end}: opening {st.opening} + "
                f"credits {st.credits} - debits {st.debits} is {st.computed_closing}, but the "
                f"closing balance is {st.closing}; rows kept as filed"
            ),
        }
    ]


def bank_period(
    st: Statement, engagement: dict[str, Any], cal: Calendar, name: str
) -> tuple[str, str]:
    """(the engagement periods the statement's dates fall in, its basis): `FY25`, or `FY25-FY26`
    across a year end; 'unaudited' when any date is in the stub, else 'audited'. Each line takes
    the period of its own date (`period_on`). E808 when no date is in the engagement."""
    stub = engagement.get("stub")
    days = [st.start, st.end, *(x.date for x in st.lines)]
    found = sorted({p for p in (period_on(d, engagement, cal) for d in days) if p is not None})
    if found:
        period = found[0] if len(found) == 1 else f"{found[0]}-{found[-1]}"
        return period, "unaudited" if stub in found else "audited"
    scope = engagement["periods"].replace(",", ", ") + (f"; stub {stub}" if stub else "")
    raise SourcePeriodInvalid(
        f"{name}: its dates {st.start} to {st.end} are in no period of the open engagement "
        f"({scope}). Nothing loaded"
    )


def excel_raw(
    path: Path,
    profile: Choice,
    root: Path | None = None,
    company: str | None = None,
    swap: bool = False,
) -> Raw:
    """An Excel statement as a `Raw`. E101/E102, E807 (the title lines it lists with long numbers
    hidden: they may hold the account number), E808. Sheets that each hold a table are all read
    (noted: one statement per file is expected). `swap`: `fin.extract.date_swap`."""
    try:
        table = read_table(path, KIND, profile, root=root, company=company)
    except LayoutUnknown as exc:
        raise LayoutUnknown(hide_numbers(exc.message)).with_context(file=path.name) from None
    sheets = sorted({r.sheet for r in table.rows})
    if len(sheets) > 1:
        note(
            path.name,
            "several_sheets",
            f"{path.name}: its sheets {', '.join(sheets)} each hold a table; all are loaded as "
            "one statement (one statement per file is expected)",
        )
    swapped = date_swap.settle(table.rows, KIND, table.profile, path.name, swap=swap)
    rows = [RawRow(r.sheet, None, r.row, r.cells) for r in table.rows]
    return Raw(
        table.profile,
        table.start,
        table.end,
        list(table.lines),
        rows,
        "excel",
        None,
        table.headers,
        (*table.said, *swapped),
    )


def mask_statement(st: Statement, masker: Masker) -> tuple[Statement, dict[str, str]]:
    """(the statement with its account number as its token and every known account number in its
    remarks and reference as a token; the known numbers: number -> token)."""
    token = masker.token(ACCOUNT, st.account)
    tokens = masker.accounts()
    lines = [
        replace(x, remarks=mask_text(x.remarks, tokens), reference=mask_text(x.reference, tokens))
        for x in st.lines
    ]
    return replace(st, account=token, lines=lines), tokens


def _insert(run: Run, con: Any, st: Statement, file_id: int, raw: Raw) -> None:
    con.execute(
        "INSERT INTO bank_statements (file_id, bank, account, currency, period_start, period_end, "
        "opening_balance, opening_from, closing_balance, closing_from, total_debits, "
        "total_credits, line_count, ties, reader, parse_path, run_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            file_id,
            st.bank,
            st.account,
            st.currency,
            st.start,
            st.end,
            st.opening,
            st.opening_from,
            st.closing,
            st.closing_from,
            st.debits,
            st.credits,
            len(st.lines),
            st.ties,
            raw.reader,
            raw.parse_path,
            run.run_id,
        ],
    )
    insert_rows(
        con,
        "bank_lines",
        [
            [
                file_id,
                x.row.sheet,
                x.row.page,
                x.row.row,
                st.bank,
                st.account,
                st.currency,
                x.date,
                x.remarks or None,
                x.reference or None,
                x.debit,
                x.credit,
                x.balance,
                run.run_id,
            ]
            for x in st.lines
        ],
        'file_id, sheet, page, "row", bank, account, currency, txn_date, remarks, reference, '
        "debit, credit, balance, run_id",
    )


def ingest_bank(
    run: Run,
    config: Config,
    company: str,
    path: Path,
    profile: Choice,
    *,
    dry: bool = False,
    swap: bool = False,
) -> Loaded:
    """Load one bank statement (see the module docstring). `dry`: in a transaction that is rolled
    back, nothing archived and no saved parse changed; the preview (`fin.diligence.preview`)."""
    name, sha256, db = path.name, sha256_of(path), company_db_path(run.root, company)
    with connect(db) as con:
        again = swap or profile is not None
        refuse_duplicate(con, require_open(con, company), name, sha256, again=again)
    with collecting(keep_cells=False) as notes:
        if path.suffix.lower() == ".pdf":
            raw = bank_pdf.read_pdf(run, config, path, sha256, profile, company)
        else:
            raw = excel_raw(path, profile, run.root, company, swap)
        st = read_statement(raw, name)
    read = Read(
        raw.profile, f"profile {raw.profile.name} (a bank statement is in its own currency)"
    )
    with connect(db, write=True) as con, run.holding(keep=not dry), scoped(con, dry):
        engagement = require_open(con, company)
        reading = KIND, raw.profile.sha256, run.run_id
        refuse_duplicate(con, engagement, name, sha256, again=swap, read=reading)
        cal = periods.read(con, config.fiscal_year_start_month)
        period, basis = bank_period(st, engagement, cal, name)
        archive = (archive_target if dry else archive_copy)(run, company, path, sha256)
        file = add_file(
            run,
            con,
            engagement,
            (KIND, name, sha256, archive),
            (period, basis, st.start, st.end, read),
        )
        file_id = file["file_id"]
        masker = Masker(con, run.run_id)
        masker.file_id = file_id
        mask_name(masker, name)
        st, tokens = mask_statement(st, masker)
        remask_lines(con, tokens)
        _insert(run, con, st, file_id, raw)
        parses = [
            p
            for (p,) in con.execute(
                "SELECT parse_path FROM bank_statements WHERE parse_path IS NOT NULL"
            ).fetchall()
        ]
        found = tie_findings(st, name)
        record(
            run, company, con, found, "file_id = ? AND check_name = 'bank_tie'", [file_id], file_id
        )
        unread = record_unread(run, company, con, notes, file)
        replaced, asked = settle(run, company, con, file)
        checked = cross_checks(run, company, con, file)
        if dry:
            shown = preview.collect(con, file, read, raw.headers, [_summary(st), *raw.said, *asked])
    if dry:
        return Loaded(file_id, period, [_summary(st)], shown)
    remember(run.root, run.run_id, raw.profile)
    remask_parses(run.root, parses, tokens)
    head = head_line(
        file, company, f"bank {period}, profile {st.profile.name}, read by {raw.reader}"
    )
    if replaced:
        head += f"; supersedes file_id {', '.join(map(str, replaced))}"
    if basis == "unaudited":
        head += f"; {period} is the stub: {UNAUDITED}"
    lines = [head, _summary(st)]
    lines += [*raw.said, *asked]
    if found:
        lines.append(
            f"{found[0]['message']} (a finding, not a failure: `fin findings list {company}`)"
        )
    lines += checked + unread
    return log_load(run, company, file, lines, archive)


_TIES = {True: "ties", False: "DOES NOT TIE", None: "not checked (a balance was derived)"}


OWED = "; its balance is what is owed (an overdraft or loan), stored as negative"


def _summary(st: Statement) -> str:
    return (
        f"bank statement {st.label}: {len(st.lines)} lines, {st.start} to {st.end}, opening "
        f"{st.opening} ({st.opening_from}), closing {st.closing} ({st.closing_from}), "
        f"{_TIES[st.ties]}{OWED if st.owed else ''}"
    )

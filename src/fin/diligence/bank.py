"""Bank statements, Excel and PDF (docs/product.md D3): `fin ingest <co> <file> --kind bank`.

A bank column profile (`templates/profiles/bank_*.toml`: ICICI, SBI, Axis; INR and USD accounts)
says how to read one bank's layout. An Excel statement is read by `fin.extract.ledger.read_table`;
a PDF by the PDF add-on the user chose (`fin.diligence.bank_pdf`). Both end as a `Raw` (the rows
with their sheet or page and row, and the header and summary text lines), which `read_statement`
turns into a `Statement`: the account, currency, period, opening and closing balance (from the
header lines, else the first row's balance minus its movement and the last row's balance) and the
transaction lines.

The statement is checked, never fixed (the rows stay as filed):

- it ties when opening + credits - debits = closing; when it does not, that is a finding
  (`bank_tie`) the user decides on, and G1 stays open until they do;
- statements of one account whose periods overlap, or whose balances do not join (a statement's
  opening is not the previous one's closing), are findings (`fin.diligence.bank_checks`).

`ingest_bank` checks the engagement and the file first (before any PDF page is sent to a parser),
reads the file, then in ONE transaction adds the `source_files` row (the engagement periods its
dates fall in: `FY25`, or `FY25-FY26` for a statement across a year end; E808 when none of its
dates is in the engagement), the `bank_statements` row, the `bank_lines` (remarks and reference as
filed, each with the engagement period of its date: a statement across a year end splits) and the
findings. Any error rolls it back. Raises E101-E105, E204, E206, E803, E807, E808, E816-E818.

The account number is masked in that transaction (`mask_statement`, `fin.diligence.bank_mask`):
`bank_statements`, `bank_lines`, findings and the summary carry its token (`ACCT-0001`), and
every known account number in remarks and reference, of this file and those loaded before (in
`bank_lines` and in the saved parses of the company's PDFs), is replaced by its token.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin import periods
from fin.audit.errors import BankHeaderMissing, LayoutUnknown, ParseError, SourcePeriodInvalid
from fin.audit.logger import Run
from fin.config import Config
from fin.db.conn import connect, scoped
from fin.diligence import bank_checks, bank_pdf, preview
from fin.diligence.bank_mask import hide_numbers, mask_text, remask_lines, remask_parses
from fin.diligence.bank_raw import Raw, RawRow
from fin.diligence.engagement import period_on, require_open
from fin.diligence.loading import (
    Loaded,
    Read,
    add_file,
    archive_copy,
    archive_target,
    insert_rows,
    log_load,
    refuse_duplicate,
)
from fin.diligence.mask import ACCOUNT, Masker
from fin.diligence.stub import UNAUDITED
from fin.extract.ledger import amount, cell_text, parse_date, read_table
from fin.extract.profile_store import Choice, remember
from fin.extract.profiles import Profile
from fin.extract.units import parse_figure, to_rupees
from fin.findings import record
from fin.ingest import sha256_of
from fin.paths import company_db_path
from fin.periods import Calendar

KIND = "bank"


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
    account: str
    currency: str
    start: date
    end: date
    opening: Decimal
    opening_from: str
    closing: Decimal
    closing_from: str
    lines: list[BankLine]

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
    def ties(self) -> bool:
        return self.computed_closing == self.closing

    @property
    def label(self) -> str:
        return f"{self.profile.bank} {self.account} {self.currency}"


def _find(pattern: re.Pattern[str] | None, lines: list[str]) -> str | None:
    """The `value` group of the first line the pattern matches."""
    if pattern is None:
        return None
    return next((m["value"] for line in lines if (m := pattern.search(line))), None)


def _money(text: str) -> Decimal:
    figure = parse_figure(text)
    assert figure is not None
    return to_rupees(figure, 1)


def _read_lines(raw: Raw, name: str) -> tuple[list[BankLine], list[str]]:
    """(the transaction lines, the header lines plus the text of each undated row)."""
    profile, lines, out = raw.profile, list(raw.lines), []
    for r in raw.rows:
        where = f"{name} {r.sheet}!{r.row}"
        when = parse_date(r.cells.get("date"), profile, where)
        if when is None:
            text = " ".join(t for v in r.cells.values() if (t := cell_text(v)))
            lines.extend([text] if text else [])
            continue
        balance = r.cells.get("balance")
        blank = balance is None or not cell_text(balance)
        out.append(
            BankLine(
                r,
                when,
                cell_text(r.cells.get("remarks")),
                cell_text(r.cells.get("reference")),
                amount(r.cells.get("debit"), profile, where),
                amount(r.cells.get("credit"), profile, where),
                None if blank else amount(balance, profile, where),
            )
        )
    return out, lines


def _edge_balance(
    header: str | None,
    row_balance: Decimal | None,
    name: str,
    profile: Profile,
    edge: tuple[str, str],
) -> tuple[Decimal, str]:
    """(balance, "header" or "rows") of an edge ("opening", "first" or "closing", "last")."""
    if header is not None:
        return _money(header), "header"
    if row_balance is not None:
        return row_balance, "rows"
    which, side = edge
    raise BankHeaderMissing(
        f"{name}: no {which} balance in the header lines and the {side} row has no balance "
        f"(profile {profile.name}, [header] {which}). Nothing loaded"
    )


def read_statement(raw: Raw, name: str) -> Statement:
    """The statement a `Raw` holds. E204 on a bad amount or no transaction row, E817 when the
    header gives no account number, or no opening balance and the first row has no balance."""
    profile = raw.profile
    out, lines = _read_lines(raw, name)
    if not out:
        raise ParseError(f"{name}: no transaction row (a dated row) below the column header")
    patterns = profile.header
    account = _find(patterns["account"], lines)
    if account is None:
        raise BankHeaderMissing(
            f"{name}: no account number in the header lines (profile {profile.name}, "
            f"[header] account = {patterns['account'].pattern!r}). Nothing loaded"
        )
    currency = (_find(patterns.get("currency"), lines) or profile.currency).upper()
    first, last = out[0], out[-1]
    derived = None if first.balance is None else first.balance - first.credit + first.debit
    opening_balance, opening_from = _edge_balance(
        _find(patterns.get("opening"), lines), derived, name, profile, ("opening", "first")
    )
    closing_balance, closing_from = _edge_balance(
        _find(patterns.get("closing"), lines), last.balance, name, profile, ("closing", "last")
    )
    return Statement(
        profile,
        account,
        currency,
        raw.start,
        raw.end,
        opening_balance,
        opening_from,
        closing_balance,
        closing_from,
        out,
    )


def tie_findings(st: Statement, name: str) -> list[dict[str, Any]]:
    """The `bank_tie` finding (columns of the `findings` table) of a statement that does not tie."""
    if st.ties:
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
    path: Path, profile: Choice, root: Path | None = None, company: str | None = None
) -> Raw:
    """An Excel statement as a `Raw`. E101/E102, E807 (the title lines it lists with long numbers
    hidden: they may hold the account number), E808; E204 when two sheets hold a table."""
    try:
        table = read_table(path, KIND, profile, root=root, company=company)
    except LayoutUnknown as exc:
        raise LayoutUnknown(hide_numbers(exc.message)).with_context(file=path.name) from None
    if len({r.sheet for r in table.rows}) > 1:
        raise ParseError(f"{path.name}: one bank statement per file; its sheets each hold a table")
    rows = [RawRow(r.sheet, None, r.row, r.cells) for r in table.rows]
    return Raw(
        table.profile, table.start, table.end, list(table.lines), rows, "excel", None, table.headers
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


def _insert(
    run: Run, con: Any, st: Statement, file: tuple[int, Raw], on: Callable[[date], str | None]
) -> None:
    """The statement and its lines; `on` gives a line's engagement period from its date."""
    file_id, raw = file
    profile = st.profile
    con.execute(
        "INSERT INTO bank_statements (file_id, bank, account, currency, period_start, period_end, "
        "opening_balance, opening_from, closing_balance, closing_from, total_debits, "
        "total_credits, line_count, ties, reader, parse_path, run_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            file_id,
            profile.bank,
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
        'file_id, sheet, page, "row", bank, account, currency, txn_date, period, remarks, '
        "reference, debit, credit, balance, run_id",
        [
            [
                file_id,
                x.row.sheet,
                x.row.page,
                x.row.row,
                profile.bank,
                st.account,
                st.currency,
                x.date,
                on(x.date),
                x.remarks or None,
                x.reference or None,
                x.debit,
                x.credit,
                x.balance,
                run.run_id,
            ]
            for x in st.lines
        ],
    )


def ingest_bank(
    run: Run, config: Config, company: str, path: Path, profile: Choice, *, dry: bool = False
) -> Loaded:
    """Load one bank statement (see the module docstring). `dry`: in a transaction that is rolled
    back, nothing archived and no saved parse changed; the preview (`fin.diligence.preview`)."""
    name, sha256, db = path.name, sha256_of(path), company_db_path(run.root, company)
    with connect(db) as con:
        refuse_duplicate(con, require_open(con, company), name, sha256)
    if path.suffix.lower() == ".pdf":
        raw = bank_pdf.read_pdf(run, config, path, sha256, profile, company)
    else:
        raw = excel_raw(path, profile, run.root, company)
    st = read_statement(raw, name)
    read = Read(
        raw.profile, f"profile {raw.profile.name} (a bank statement is in its own currency)"
    )
    with connect(db, write=True) as con, run.holding(keep=not dry), scoped(con, dry):
        engagement = require_open(con, company)
        refuse_duplicate(con, engagement, name, sha256)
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
        st, tokens = mask_statement(st, masker)
        remask_lines(con, tokens)
        _insert(run, con, st, (file_id, raw), lambda d: period_on(d, engagement, cal))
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
        checked = bank_checks.record_all(run, company, con, engagement["engagement_id"])
        if dry:
            shown = preview.collect(con, file, read, raw.headers, [_summary(st)])
    if dry:
        return Loaded(file_id, period, [_summary(st)], shown)
    remember(run.root, run.run_id, raw.profile)
    remask_parses(run.root, parses, tokens)
    head = (
        f"loaded as source file_id {file_id} (bank {period}, profile {st.profile.name}, read by "
        f"{raw.reader})"
    )
    if basis == "unaudited":
        head += f"; {period} is the stub: {UNAUDITED}"
    lines = [head, _summary(st)]
    if found:
        lines.append(
            f"{found[0]['message']} (a finding, not a failure: `fin findings list {company}`)"
        )
    lines += [
        f"{f['message']} (a finding: `fin findings list {company}`)"
        for f in checked.get(file_id, [])
    ]
    return log_load(run, company, file, lines, archive)


def _summary(st: Statement) -> str:
    return (
        f"bank statement {st.label}: {len(st.lines)} lines, {st.start} to {st.end}, opening "
        f"{st.opening} ({st.opening_from}), closing {st.closing} ({st.closing_from}), "
        f"{'ties' if st.ties else 'DOES NOT TIE'}"
    )

"""`fin disclosures load|list`: Claude's reading of notes to accounts and notices, stored in
`disclosures` and shown as one schedule per kind.

Loading the same document again replaces its rows. Each counterparty is matched on load: a register
customer or vendor gets its token (the registers carry tokens: docs/decisions/README.md, "Masking"),
a loaded ledger's name (ignoring case and spaces) becomes that ledger, anything else stays as read.
The view `related_party_matches` then matches it to the customers, vendors and ledgers (a ledger
through the token of its name). Nature and relationship are stored as read. A `ledger` must be a
ledger of the engagement's loaded trial balance or Ledger Vouchers (E940). Whether a Claude-read
figure is trusted is the user's decision: rows are stored with read_by 'ai:claude' and printed as
not verified. A Form 26AS table fin reads itself (`fin.disclosures.form_26as`) has read_by 'fin'.
"""

import hashlib
from pathlib import Path
from typing import Any

import duckdb

from fin.actor import CLAUDE, label
from fin.audit.errors import DisclosureReadingInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import company_database, require_open, rupees
from fin.diligence.mask import Parties
from fin.disclosures import form_26as
from fin.disclosures.reading import BOOKS, KINDS, read_rows
from fin.evidence import shown
from fin.extract.profiles import norm
from fin.reconcile import periods_of

FIN = "fin"
COLUMNS = (
    "kind", "period", "counterparty", "nature", "amount", "forum", "stage", "assessment_year",
    "demand", "paid_under_protest", "relationship", "books", "ledger", "section", "quarter",
    "audit_item", "page", "cell",
)  # fmt: skip


def _ledgers(con: duckdb.DuckDBPyConnection, engagement_id: int) -> set[str]:
    return {
        ledger
        for (ledger,) in con.execute(
            "SELECT t.ledger FROM trial_balance t JOIN source_files f USING (file_id) "
            "WHERE f.engagement_id = ? AND f.status = 'loaded' AND t.row_type = 'ledger' "
            "UNION SELECT b.ledger FROM ledger_blocks b JOIN source_files f USING (file_id) "
            "WHERE f.engagement_id = ? AND f.status = 'loaded'",
            [engagement_id, engagement_id],
        ).fetchall()
    }


def _match(parties: Parties, rows: list[dict[str, Any]], ledgers: set[str]) -> None:
    """Ledgers to the ledger as loaded (ignoring case and spaces), counterparties to a register
    token or a loaded ledger, else as read. E940 for a ledger in no loaded file."""
    by_key = {norm(ledger): ledger for ledger in ledgers}
    unknown = []
    for row in rows:
        ledger = row["ledger"]
        if ledger is not None:
            row["ledger"] = by_key.get(norm(ledger))
            if row["ledger"] is None:
                unknown.append(f"line {row['line']}")
    for row in rows:
        value = row["counterparty"]
        if value is not None:
            value = " ".join(value.split())
            row["counterparty"] = parties.token(value) or by_key.get(norm(value)) or value
    if unknown:
        raise DisclosureReadingInvalid(
            f"{', '.join(unknown)}: the ledger is in no loaded trial balance or Ledger Vouchers of "
            "the engagement (use the ledger as `fin map ledgers` lists it); nothing recorded"
        )


def load(run: Run, company: str, path: Path, reading: Path | None = None) -> list[dict[str, Any]]:
    """Store the reading's items (without one, a Form 26AS table's, `form_26as`) for the open
    engagement, replacing an earlier load of the same document. E803 without an open engagement;
    E940 (nothing recorded)."""
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        engagement_id = engagement["engagement_id"]
        periods = periods_of(engagement)
        if reading is None:
            rows, name, read_by = form_26as.rows(path, periods, COLUMNS), path.name, FIN
        else:
            rows, name, read_by = read_rows(reading, periods), reading.name, CLAUDE
        old = con.execute(
            "DELETE FROM disclosure_files WHERE engagement_id = ? AND sha256 = ? RETURNING file_id",
            [engagement_id, sha256],
        ).fetchall()
        for (file_id,) in old:
            con.execute("DELETE FROM disclosures WHERE file_id = ?", [file_id])
        new = con.execute(
            "INSERT INTO disclosure_files (engagement_id, file_name, sha256, reading_name, run_id, "
            "loaded_at) VALUES (?, ?, ?, ?, ?, ?) RETURNING file_id",
            [engagement_id, path.name, sha256, name, run.run_id, utcnow()],
        ).fetchone()
        assert new is not None
        _match(Parties(con), rows, _ledgers(con, engagement_id))
        marks = ", ".join("?" for _ in COLUMNS)
        now = utcnow()
        for row in rows:
            con.execute(
                f"INSERT INTO disclosures (engagement_id, file_id, {', '.join(COLUMNS)}, read_by, "
                f"run_id, created_at) VALUES (?, ?, {marks}, ?, ?, ?)",
                [engagement_id, new[0], *(row[c] for c in COLUMNS), read_by, run.run_id, now],
            )
        run.event(
            "disclosures",
            f"{len(rows)} items read from {path.name} loaded",
            context={"company": company, "file_id": new[0]},
        )
        return [r for r in read(con, engagement_id) if r["file_id"] == new[0]]


def read(
    con: duckdb.DuckDBPyConnection, engagement_id: int, kind: str | None = None
) -> list[dict[str, Any]]:
    """The engagement's items (only `kind`), by schedule, period and id, with their file name."""
    return fetch_dicts(
        con,
        "SELECT d.*, f.file_name, read_at(d.cell, d.page) AS read_at FROM disclosures d "
        "JOIN disclosure_files f USING (file_id) "
        "WHERE d.engagement_id = ? AND (? IS NULL OR d.kind = ?) "
        "ORDER BY list_position(?::VARCHAR[], d.kind), d.period, d.disclosure_id",
        [engagement_id, kind, kind, list(KINDS)],
    )


def list_disclosures(run: Run, company: str, kind: str | None = None) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, require_open(con, company)["engagement_id"], kind)


def tds_credits(run: Run, company: str) -> list[dict[str, Any]]:
    """Per period, the Form 26AS credits read beside the confirmed TDS ledgers (view
    `tds_credits`)."""
    with company_database(run, company) as con:
        engagement_id = require_open(con, company)["engagement_id"]
        return fetch_dicts(
            con,
            "SELECT * FROM tds_credits WHERE engagement_id = ? ORDER BY period",
            [engagement_id],
        )


def format_tds(rows: list[dict[str, Any]]) -> str:
    """One line per period: 26AS credits against the TDS ledgers, or why there is no comparison."""
    out = []
    for r in rows:
        credited = shown(rupees(r["credits"]), r["class"])
        line = f"{r['period']} Form 26AS credits {credited} ({r['source']})"
        if r["ledger_balance"] is None:
            out.append(f"{line}; {r['note']}")
            continue
        out.append(
            f"{line} against TDS ledgers {rupees(r['ledger_balance'])} ({r['ledger_source']}), "
            f"difference {rupees(r['difference'])}"
        )
    return "\n".join(out)


def _fields(row: dict[str, Any]) -> list[str]:
    out = [f"amount {rupees(row['amount'])}"] if row["amount"] is not None else []
    for name in ("relationship", "forum", "stage", "assessment_year", "section", "quarter",
                 "audit_item"):  # fmt: skip
        if row[name]:
            out.append(f"{name.replace('_', ' ')} {row[name]}")
    for name in ("demand", "paid_under_protest"):
        if row[name] is not None:
            out.append(f"{name.replace('_', ' ')} {rupees(row[name])}")
    if row["books"]:
        ledger = f" {row['ledger']}" if row["ledger"] else ""
        out.append(f"compared with books {row['books']}{ledger}")
    return out


def format_schedules(rows: list[dict[str, Any]]) -> str:
    """One block per kind (a schedule), its file named once when it is one; then who read them
    (a row of fin's own is marked when others are not)."""
    readers = {row["read_by"] for row in rows}
    told = sorted(label(reader) for reader in readers - {FIN})
    out: list[str] = []
    for kind in KINDS:
        chosen = [row for row in rows if row["kind"] == kind]
        if not chosen:
            continue
        files = {row["file_name"] for row in chosen}
        one = f", {files.pop()}" if len(files) == 1 else ""
        out.append(f"{kind} ({len(chosen)}){one}")
        for row in chosen:
            party = f" {row['counterparty']}" if row["counterparty"] else ""
            fields = "".join(f", {field}" for field in _fields(row))
            place = row["read_at"] if one else f"{row['file_name']} {row['read_at']}"
            place += ", read by fin" if told and row["read_by"] == FIN else ""
            out.append(
                f"  #{row['disclosure_id']} {row['period']}{party}: {row['nature']}{fields} "
                f"({place})"
            )
    if not out:
        return "no disclosures"
    others = "the others " if told and FIN in readers else ""
    last = f"{others}read by {', '.join(told)}, not verified" if told else "read by fin"
    return "\n".join([*out, last])


UNCOMPARED = (
    "{n} related party transactions have no `books` value, so the rpt_vs_books comparison cannot "
    "use them: add `books` ({books}; a debit or credit also needs `ledger`) "
    "and load the reading again"
)


def uncompared(rows: list[dict[str, Any]]) -> list[str]:
    """What a load says of related party transactions no comparison can use (no `books`)."""
    n = sum(r["kind"] == "related_party_transaction" and r["books"] is None for r in rows)
    return [UNCOMPARED.format(n=n, books=", ".join(BOOKS))] if n else []

"""Saved checks, proposed and confirmed (SPEC-23 row 5; docs/forensic.md, "Saved checks").

A saved check is SQL over a company's loaded views that the agent proposes and the user confirms:

- a flag check (form `flags`): one SELECT whose rows are flagged rows; `fin forensic run` runs it
  as test `check:<name>` into forensic_flags (`fin.forensic.checks`);
- a compare check (form `compare`): two SELECTs compared by a key column into reconciliation
  lines; `fin reconcile` runs it as `check:<name>` (`fin.reconcile.saved_checks`).

Their lines are raised with `fin query raise --flags|--items`: queried, never fixed. `propose` runs
the SQL once (`fin.checks.sql`, read-only) and stores the check `proposed` with what it returned;
only the user confirms or rejects it (`decide`, `fin.proposals`, as for saved metrics), and only the
user withdraws a confirmed one (`withdraw`: it no longer runs, and it stays listed with who withdrew
it). A name is used once (of any status, the company's or one for every company): a changed SQL is a
new check under a new name. A check is saved for one company (its database) or for every company
(`--all`: shared/dictionary.duckdb), previewed on the company named. A saved check is not an input
of gate G2 (reading R5).
"""

import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import duckdb

from fin.actor import label as actor_label
from fin.audit.errors import DependencyMissing, SavedCheckInvalid, SavedCheckUnknown
from fin.audit.logger import Run
from fin.checks.sql import as_text, preview
from fin.db.conn import connect, no_company_message, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.paths import companies_dir, company_db_path, dictionary_db_path
from fin.proposals import NAME, decision, status_sql, values, withdrawal
from fin.query.write import backup

FORMS = ("flags", "compare")
EVERY_COMPANY = "every company"
CENT = Decimal("0.01")
MAX_TOLERANCE = Decimal(10) ** 18
PREFIX = "check:"
COLUMNS = (
    "name", "form", "definition", "sql_text", "left_sql", "right_sql", "key_column", "tolerance",
    "sha256", "status", "actor", "on_request", "added_at", "run_id", "decided_run_id",
    "decided_at", "preview",
)  # fmt: skip
_NAMES = ", ".join(COLUMNS)
_SELECT = f"SELECT {_NAMES} FROM saved_checks ORDER BY added_at, name"  # noqa: S608
_INSERT = f"INSERT INTO saved_checks ({_NAMES}) VALUES ({', '.join('?' * len(COLUMNS))})"  # noqa: S608
_STATUS_SQL = status_sql("saved_checks", "name")


def _read(con: duckdb.DuckDBPyConnection, shared: bool) -> list[dict[str, Any]]:
    return [{**row, "shared": shared} for row in fetch_dicts(con, _SELECT)]


def shared_rows(root: Path | None) -> list[dict[str, Any]]:
    """The checks saved for every company, of every status (none without a dictionary)."""
    if root is None or not dictionary_db_path(root).is_file():
        return []
    with connect(dictionary_db_path(root)) as con:
        return _read(con, True)


def own_rows(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """The company's own checks (`con` open on its database), of every status."""
    return _read(con, False)


def confirmed(con: duckdb.DuckDBPyConnection, root: Path | None, form: str) -> list[dict[str, Any]]:
    """The confirmed checks of `form` a company runs: those for every company, then its own."""
    rows = shared_rows(root) + own_rows(con)
    return [r for r in rows if r["status"] == "confirmed" and r["form"] == form]


def find(con: duckdb.DuckDBPyConnection, root: Path | None, name: str) -> dict[str, Any]:
    """A confirmed check by its test or reconciliation name (`check:<name>`). E722 when the
    company runs no confirmed check of that name."""
    bare = name.removeprefix(PREFIX)
    for row in shared_rows(root) + own_rows(con):
        if row["name"] == bare and row["status"] == "confirmed":
            return row
    raise SavedCheckUnknown(f"no confirmed saved check {bare} (`uv run fin check list`)")


def _company_path(root: Path, company: str) -> Path:
    path = company_db_path(root, company)
    if not path.is_file():
        raise DependencyMissing(no_company_message(company))
    ensure_database(path, "company")
    return path


def _company_rows(path: Path) -> list[dict[str, Any]]:
    with connect(path) as con:
        return own_rows(con)


def _tolerance(text: str | None) -> Decimal:
    try:
        value = Decimal(str(text))
    except InvalidOperation as exc:
        raise SavedCheckInvalid(f"tolerance {text!r} is not an amount in rupees") from exc
    if not value.is_finite() or not 0 <= value < MAX_TOLERANCE or value != value.quantize(CENT):
        raise SavedCheckInvalid(
            f"tolerance {text!r}: rupees, 0 or more and under 10^18, at most two decimals"
        )
    return value


def _texts(form: str, sql: str | None, left: str | None, right: str | None,
           key: str | None, tolerance: str | None) -> dict[str, Any]:  # fmt: skip
    """The check's SQL texts for its form. E720 when one the form needs is missing or empty."""
    if form == "flags":
        if not (sql or "").strip() or any(v is not None for v in (left, right, key, tolerance)):
            raise SavedCheckInvalid(
                "a flag check is one SELECT (--sql); --left, --right, --key and --tolerance are "
                "for a compare check"
            )
        return {"sql_text": sql, "left_sql": None, "right_sql": None, "key_column": None,
                "tolerance": None}  # fmt: skip
    if form != "compare":
        raise SavedCheckInvalid(f"a check is of form {' or '.join(FORMS)}, not {form!r}")
    if not all((v or "").strip() for v in (left, right, key)) or tolerance is None or sql:
        raise SavedCheckInvalid(
            "a compare check is two SELECTs (--left, --right) with --key and --tolerance, and "
            "no --sql"
        )
    return {"sql_text": None, "left_sql": left, "right_sql": right,
            "key_column": (key or "").strip(), "tolerance": _tolerance(tolerance)}  # fmt: skip


def sha256_of(form: str, texts: dict[str, Any]) -> str:
    """The hash of what the check runs: its form, SQL texts, key and tolerance."""
    parts = [form, *(str(texts[k]) for k in ("sql_text", "left_sql", "right_sql", "key_column",
                                              "tolerance"))]  # fmt: skip
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def propose(
    run: Run,
    company: str,
    name: str,
    *,
    form: str,
    definition: str,
    sql: str | None = None,
    left: str | None = None,
    right: str | None = None,
    key: str | None = None,
    tolerance: str | None = None,
    every_company: bool = False,
    actor: str,
) -> dict[str, Any]:
    """Run the check once on `company`'s database, read-only, and store it `proposed` (for every
    company with `every_company`) with what it returned. E720 when the name is not usable or used,
    the definition is empty, or the SQL is refused; E810 when it names mask_values; E001 without
    the company's database."""
    if not NAME.fullmatch(name):
        raise SavedCheckInvalid(f"{name!r} is not a check name (lower-case letters, digits, '_')")
    if not definition.strip():
        raise SavedCheckInvalid("give the definition: what the check flags or compares, in words")
    texts = _texts(form, sql, left, right, key, tolerance)
    root = run.root
    path = _company_path(root, company)
    others = sorted(companies_dir(root).glob("*.duckdb")) if every_company else [path]
    taken = {r["name"] for r in shared_rows(root)}
    taken |= {r["name"] for other in others for r in _company_rows(other)}
    if name in taken:
        raise SavedCheckInvalid(
            f"{name} is already a saved check; a changed check takes a new name"
        )
    row: dict[str, Any] = {"name": name, "form": form, "definition": definition.strip(), **texts,
           "sha256": sha256_of(form, texts), "status": "proposed", "actor": actor,
           "on_request": False, "added_at": utcnow(), "run_id": run.run_id,
           "decided_run_id": None, "decided_at": None}  # fmt: skip
    with connect(path) as con:
        shown = preview(con, row)
    row["preview"] = as_text(shown)
    target = dictionary_db_path(root) if every_company else path
    backup(root, target, run)
    with connect(target, write=True) as con:
        con.execute(_INSERT, [row[c] for c in COLUMNS])
    where = EVERY_COMPANY if every_company else company
    run.event("checks", f"proposed {form} check {name} for {where} ({shown['count']} rows now)")
    return shown_row({**row, "shared": every_company}) | {
        "company": company,
        "next": f"the user confirms it (fin check confirm {company} {name}) or rejects it "
        f"(fin check reject {company} {name})",
    }


def _located(root: Path, company: str, name: str) -> tuple[Path, dict[str, Any]]:
    """(the database that holds the check, its row): the company's own, else one for every
    company. E722 when there is none."""
    path = _company_path(root, company)
    for where, rows in ((path, _company_rows(path)), (dictionary_db_path(root), shared_rows(root))):
        for row in rows:
            if row["name"] == name:
                return where, row
    raise SavedCheckUnknown(
        f"no saved check {name} for {company} (`uv run fin check list {company}`)"
    )


def decide(run: Run, company: str, name: str, target: str, *, actor: str) -> dict[str, Any]:
    """Confirm or reject a proposed check (`target`: "confirmed" or "rejected"), the company's
    own or one for every company. E722 when there is no such check or it is not proposed."""
    path, row = _located(run.root, company, name)
    decided = decision(row, name, target, actor, run.run_id, what="check",
                       refused=SavedCheckUnknown)  # fmt: skip
    backup(run.root, path, run)
    with connect(path, write=True) as con:
        con.execute(_STATUS_SQL, values(decided, name))
    row.update(decided)
    where = EVERY_COMPANY if row["shared"] else company
    run.event("checks", f"check {name} of {where} {target}")
    return shown_row(row) | {"company": company}


def withdraw(run: Run, company: str, name: str, *, actor: str) -> dict[str, Any]:
    """Withdraw a confirmed check (the company's own or one for every company): it no longer runs
    in `fin forensic run` or `fin reconcile`; its row, run and name stay. E722 when there is no
    such check or it is not confirmed."""
    path, row = _located(run.root, company, name)
    done = withdrawal(row, name, actor, run.run_id, what="check", refused=SavedCheckUnknown)
    backup(run.root, path, run)
    with connect(path, write=True) as con:
        con.execute(_STATUS_SQL, values(done, name))
    row.update(done)
    where = EVERY_COMPANY if row["shared"] else company
    run.event("checks", f"check {name} of {where} withdrawn")
    return shown_row(row) | {"company": company}


def shown_row(row: dict[str, Any]) -> dict[str, Any]:
    """A check as `fin check list|show` and the screens give it: its fields, who decided it,
    and the preview parsed."""
    keep = ("name", "form", "definition", "sql_text", "left_sql", "right_sql", "key_column",
            "sha256", "status", "shared", "actor", "on_request", "added_at", "run_id",
            "decided_run_id")  # fmt: skip
    tolerance = row.get("tolerance")
    return {k: row.get(k) for k in keep} | {
        "test": PREFIX + str(row["name"]),
        "tolerance": None if tolerance is None else str(tolerance),
        "actor_label": actor_label(str(row["actor"])),
        "preview": json.loads(row["preview"]) if row.get("preview") else {},
    }


def list_checks(root: Path, company: str) -> list[dict[str, Any]]:
    """The checks the company has (its own, then those for every company), of every status."""
    path = _company_path(root, company)
    return [shown_row(r) for r in _company_rows(path) + shared_rows(root)]


def show(root: Path, company: str, name: str) -> dict[str, Any]:
    """One check of the company (its own or one for every company). E722 when there is none."""
    return shown_row(_located(root, company, name)[1])


def proposed_count(root: Path, company: str | None) -> int:
    """Proposed checks waiting for the user: the company's own and those for every company."""
    found = sum(r["status"] == "proposed" for r in shared_rows(root))
    if company is not None and company_db_path(root, company).is_file():
        found += sum(
            r["status"] == "proposed" for r in _company_rows(company_db_path(root, company))
        )
    return found

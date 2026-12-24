"""Plain tables: a file stored as it is (`fin.plain.read`) in the company database's schema `plain`,
one table per sheet, each row with its sheet row (`source_row`), so evidence still points to the
file and sheet!row. Nothing a company sent is out of reach of `fin sql`:

- `fin ingest` stores every Excel, CSV, Word and PowerPoint file no kind reads (`load_all`), and
  the sheets of a workbook its kind left out (`replace`);
- `fin ingest <co> <file> --kind table` stores one file the user names (`load_table`).

A file loaded later as its kind takes the place of its plain tables (`replace`). The original is
copied to `archive/<company>/<sha256>.<ext>`; then ONE transaction adds the `table_files` row, one
`table_sheets` row per table and the tables with their rows. The same file again is E105.

A diligence source file no column profile reads (E807), named by its kind, is loaded this way too
(`or_table`), with a finding on the file (check `no_profile`): the raw grid is kept, and Claude can
still propose a profile (`fin profile propose`) for the user to confirm and load the file with its
kind. Only the kinds with no masked field (`UNMASKED`).

Masking keeps its rules (docs/diligence.md, "Masking"): fin does not know what a plain table's
columns hold, so it makes no new token, but a cell or header that is a value masked elsewhere (a
customer, vendor, employee or user, whatever kind it was masked as) is stored as its token, and a
known bank account number in a text cell as its token. Plain tables never feed statements,
metrics, checks or reconciliations (a cost's place in the notes gives EBITDA a note, never a figure:
`fin.plain.expense_notes`); they are read with `fin sql` (`SELECT * FROM plain.<table>`)."""

import multiprocessing
import os
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DuplicateFile, FinError, LayoutUnknown
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import insert_rows
from fin.diligence.bank_mask import mask_text
from fin.diligence.loading import Loaded, archive_copy
from fin.diligence.mask import Masker
from fin.extract.profiles import norm
from fin.extract.quick import sheet_names
from fin.findings import record
from fin.ingest_read import sha256_of
from fin.paths import company_db_path
from fin.plain import expense_notes
from fin.plain.read import ROW, WORKBOOK, Mask, Sheet, identifier, read_tables, unique

TABLE = "table"
SCHEMA = "plain"
NO_PROFILE = "no_profile"
UNMASKED = ("trial_balance", "ledger_vouchers", "fixed_assets", "stock")
WORKERS = 4
LARGE = 2_000_000
"""Files of fewer bytes in all are read before a second process would have started."""
_READ = (
    "trial_balance", "ledger_entries", "register_lines", "payroll_lines", "bank_lines",
    "orderbook_lines", "gst_returns", "gstr2b_lines", "fixed_asset_lines", "stock_lines",
)  # fmt: skip
"""The tables a source file's rows go to, each row with its sheet."""


@dataclass(frozen=True)
class Known:
    """A text as its token when it is a known masked value, with the known account numbers in it as
    their tokens; otherwise as it is. Plain data, so another process can read a file with it."""

    names: dict[str, str]
    accounts: dict[str, str]

    def __call__(self, text: str) -> str:
        found = self.names.get(norm(text)) if self.names else None
        return found or (mask_text(text, self.accounts) if self.accounts else text)


def masking(con: duckdb.DuckDBPyConnection) -> Mask:
    masker = Masker(con, "")
    return Known(masker.by_key, masker.accounts())


def _names(path: Path, tables: list[Sheet], taken: set[str]) -> list[str]:
    stem = path.stem
    return [
        unique(identifier(stem if len(tables) == 1 else f"{stem} {t.sheet}", "t"), taken)
        for t in tables
    ]


def plan(root: Path, company: str, path: Path) -> list[dict[str, Any]]:
    """What loading `path` as a table would store, nothing written: each table's name, sheet,
    header row, columns with their types and row count (`fin ingest --check --kind table`)."""
    db = company_db_path(root, company)
    taken: set[str] = set()
    mask: Mask = str
    if db.is_file():
        with connect(db) as con:
            mask = masking(con)
            taken = {n for (n,) in con.execute("SELECT table_name FROM table_sheets").fetchall()}
    tables = read_tables(path, mask)
    return [
        {
            "table": f"{SCHEMA}.{name}",
            "sheet": t.sheet,
            "header_row": t.header_row,
            "above": len(t.above),
            "totals": len(t.totals),
            "columns": [{"name": c.name, "header": c.header, "type": c.type} for c in t.columns],
            "rows": len(t.rows),
        }
        for name, t in zip(_names(path, tables, taken), tables, strict=True)
    ]


def format_plan(path: Path, tables: list[dict[str, Any]]) -> list[str]:
    """`plan` as lines: each table with its rows and its columns' names and types."""
    lines = [f"{path.name} read as plain tables:"]
    for t in tables:
        aside = _aside(t["header_row"], t["above"], t["totals"])
        lines.append(f"  {t['table']}: {t['rows']} rows{_of_sheet(t['sheet'])}{aside}")
        lines.append("    " + ", ".join(f"{c['name']} {c['type']}" for c in t["columns"]))
    return lines


def _of_sheet(sheet: str | None) -> str:
    return "" if sheet is None else f" (sheet {sheet!r})"


def _aside(header_row: int, above: int, totals: int) -> str:
    """What of the sheet is not a row of its table, and where it is kept."""
    said = f", header row {header_row}" if header_row > 1 else ""
    if above:
        said += f", {above} rows above it kept as text (table_sheets.above)"
    if totals:
        said += f", {totals} total rows left out (table_sheets.totals)"
    return said if header_row else ", stored whole as text"


def _create(con: duckdb.DuckDBPyConnection, file_id: int, name: str, table: Sheet) -> None:
    typed = [f'"{c.name}" {c.type}' for c in table.columns]
    columns = ", ".join([f"{ROW} INTEGER NOT NULL", *typed])
    con.execute(f'CREATE TABLE {SCHEMA}."{name}" ({columns})')
    if table.rows:
        names = ", ".join([ROW, *(f'"{c.name}"' for c in table.columns)])
        insert_rows(con, f'{SCHEMA}."{name}"', [[n, *values] for n, values in table.rows], names)
    con.execute(
        "INSERT INTO table_sheets (table_name, file_id, sheet, header_row, column_count, "
        "row_count, above, totals) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [name, file_id, table.sheet, table.header_row, len(table.columns), len(table.rows),
         "\n".join(table.above) or None, "\n".join(table.totals) or None],
    )  # fmt: skip


def _no_profile(path: Path, sha256: str, why: LayoutUnknown) -> dict[str, Any]:
    """The finding; `other_sha256` holds the file's own sha256, so only loading these same bytes
    with their kind resolves it (`fin.diligence.sources`)."""
    kind = (why.context or {}).get("kind")
    return {
        "file_name": path.name,
        "other_sha256": sha256,
        "check_name": NO_PROFILE,
        "finding": NO_PROFILE,
        "statement": kind,
        "label": path.name,
        "message": f"{why.message} Loaded as plain tables until then: loading it with its kind "
        "resolves this finding (remove the tables with fin document delete-table)",
    }


def or_table(run: Run, file: tuple[str, Path, str], load: Callable[[], Loaded]) -> Loaded:
    """`load()`; when no column profile of the kind reads the file (E807) and the kind has no
    masked field, the file as plain tables with a `no_profile` finding naming the proposal step,
    unless its plain tables are there already. `file`: (company, path, kind)."""
    company, path, kind = file
    try:
        return load()
    except LayoutUnknown as exc:
        if kind not in UNMASKED or not (exc.context or {}).get("kind"):
            raise
        with connect(company_db_path(run.root, company)) as con:
            if _loads(con, sha256_of(path)):
                raise
        return load_table(run, company, path, exc)


def _loads(con: duckdb.DuckDBPyConnection, sha256: str) -> dict[int, set[str | None]]:
    """The plain table loads of a content: file_id -> the sheets it holds."""
    found: dict[int, set[str | None]] = {}
    for file_id, sheet in con.execute(
        "SELECT file_id, sheet FROM table_files JOIN table_sheets USING (file_id) WHERE sha256 = ?",
        [sha256],
    ).fetchall():
        found.setdefault(file_id, set()).add(sheet)
    return found


def drop(con: duckdb.DuckDBPyConnection, file_id: int) -> list[str]:
    """Drop the tables of one load and its rows; their names."""
    names = [
        n
        for (n,) in con.execute(
            "DELETE FROM table_sheets WHERE file_id = ? RETURNING table_name", [file_id]
        ).fetchall()
    ]
    for name in names:
        con.execute(f'DROP TABLE {SCHEMA}."{name}"')
    con.execute("DELETE FROM table_files WHERE file_id = ?", [file_id])
    con.execute("DELETE FROM expense_note_lines WHERE file_id = ?", [file_id])
    return sorted(names)


def _store(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, path: Path, sha256: str,
    tables: list[Sheet],
) -> tuple[int, list[str]]:  # fmt: skip
    """Add one load's rows and tables, in place of an earlier load of the same content; its file_id
    and the tables' names."""
    archive = archive_copy(run, company, path, sha256)
    for earlier in _loads(con, sha256):
        drop(con, earlier)
    [(file_id,)] = con.execute(
        "INSERT INTO table_files (file_name, sha256, archive_path, run_id, loaded_at) "
        "VALUES (?, ?, ?, ?, ?) RETURNING file_id",
        [path.name, sha256, archive, run.run_id, utcnow()],
    ).fetchall()
    taken = {n for (n,) in con.execute("SELECT table_name FROM table_sheets").fetchall()}
    names = _names(path, tables, taken)
    for name, table in zip(names, tables, strict=True):
        _create(con, file_id, name, table)
        noted = [[file_id, sha256, table.sheet, *line] for line in expense_notes.lines(table)]
        if noted:
            insert_rows(con, "expense_note_lines", noted)
    run.event(
        "ingest",
        f"{path.name}: stored as {len(names)} plain tables (table load {file_id})",
        file=f"{company}/{path.name}",
        context={"table_load": file_id, "kind": TABLE, "tables": names, "archive": archive},
    )
    return file_id, names


def load_table(run: Run, company: str, path: Path, why: LayoutUnknown | None = None) -> Loaded:
    """Load `path` as plain tables; what it stored. `why`: the E807 of a source file no profile
    reads, recorded as a finding in the same transaction. E101, E102, E105, E204."""
    db = company_db_path(run.root, company)
    sha256 = sha256_of(path)
    with connect(db) as con:
        earlier = _loads(con, sha256)
        mask = masking(con)
    tables = read_tables(path, mask)
    for file_id, sheets in earlier.items():
        if sheets == {t.sheet for t in tables}:
            raise DuplicateFile(
                f"{path.name}: already loaded as table load {file_id} (same sha256)"
            )
    with connect(db, write=True) as con, run.holding(), transaction(con):
        file_id, names = _store(run, company, con, path, sha256, tables)
        if why is not None:
            where = f"other_sha256 = ? AND check_name = '{NO_PROFILE}'"
            record(run, company, con, [_no_profile(path, sha256, why)], where, [sha256])
    lines = [f"loaded as table load {file_id}: {len(tables)} tables"] + [
        f"{SCHEMA}.{name}: {len(t.rows)} rows, {len(t.columns)} columns{_of_sheet(t.sheet)}"
        + _aside(t.header_row, len(t.above), len(t.totals))
        for name, t in zip(names, tables, strict=True)
    ]
    if why is not None:
        lines.append(f"finding: {why.message} (`fin findings list {company}`)")
    run.loaded += 1
    return Loaded(file_id, None, lines)


def _read(job: tuple[Path, Mask]) -> list[Sheet] | FinError:
    try:
        return read_tables(*job)
    except FinError as exc:
        return exc


def _each(paths: list[Path], mask: Mask) -> Iterator[list[Sheet] | FinError]:
    """The tables of each file, in order: large ones are read by several processes at once."""
    jobs = [(path, mask) for path in paths]
    if len(jobs) < 2 or sum(path.stat().st_size for path in paths) < LARGE:
        yield from map(_read, jobs)
        return
    workers = min(WORKERS, os.cpu_count() or 1, len(jobs))
    with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn")) as pool:
        yield from pool.map(_read, jobs)


def load_all(
    run: Run, company: str, files: Iterable[tuple[Path, str]]
) -> Iterator[tuple[int, FinError | None]]:
    """Store each file (path, sha256) as plain tables, each in its own transaction on one connection
    (opening the database for each took longer than storing it): how many tables it made, or the
    error it could not be read with."""
    given = list(files)
    if not given:
        return
    with connect(company_db_path(run.root, company), write=True) as con:
        read = _each([path for path, _ in given], masking(con))
        for (path, sha256), tables in zip(given, read, strict=True):
            if isinstance(tables, FinError):
                yield 0, tables
                continue
            with run.holding(), transaction(con):
                _store(run, company, con, path, sha256, tables)
            run.loaded += 1
            yield len(tables), None


def replace(run: Run, company: str, path: Path, sha256: str, parts: tuple[str, ...] = ()) -> int:
    """After `path` was loaded as its kind: its plain tables go, but the sheets of a workbook that
    no row was read from (notes, a summary), or only in part (`parts`, as `fin ingest` names them),
    are kept or stored as plain tables; how many. A load no row was read from replaces nothing."""
    db = company_db_path(run.root, company)
    with connect(db) as con:
        earlier = _loads(con, sha256)
        read = {
            sheet
            for table in _READ
            for (sheet,) in con.execute(
                f"SELECT DISTINCT sheet FROM {table} WHERE file_id IN "  # noqa: S608
                "(SELECT file_id FROM source_files WHERE sha256 = ?)",
                [sha256],
            ).fetchall()
        } | {
            sheet
            for (sheet,) in con.execute(
                "SELECT DISTINCT sheet FROM raw_values JOIN documents USING (doc_id) "
                "WHERE sha256 = ?",
                [sha256],
            ).fetchall()
        }
        mask = masking(con)
    if not read:
        return 0
    rest = [
        title
        for title in (sheet_names(path) if path.suffix.lower() in WORKBOOK else [])
        if title not in read or any(p.startswith(f"{title} from row ") for p in parts)
    ]
    tables = read_tables(path, mask, rest) if rest else []
    if not tables and not earlier:
        return 0
    with connect(db, write=True) as con, run.holding(), transaction(con):
        if tables:
            _store(run, company, con, path, sha256, tables)
        else:
            for file_id in earlier:
                drop(con, file_id)
    return len(tables)

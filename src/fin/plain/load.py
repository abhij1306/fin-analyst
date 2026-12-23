"""`fin ingest <co> <file> --kind table`: store a file no kind reads as plain tables
(`fin.plain.read`) in the company database's schema `plain`, one table per sheet, each row with
its sheet row (`source_row`), so evidence still points to the file and sheet!row.
The user chooses this kind, or fin uses it for a file no column profile reads.

The load refuses a file already loaded as a table (same sha256, E105), reads it, copies the original
to `archive/<company>/<sha256>.<ext>`, then in ONE transaction adds the `table_files` row, one
`table_sheets` row per table and the tables with their rows. Any error rolls it back.

A diligence source file no column profile reads (E807) is loaded this way too (`or_table`), with a
finding on the file (check `no_profile`): the raw grid is kept, and Claude can still propose a
profile (`fin profile propose`) for the user to confirm and load the file with its kind. Only the
kinds with no masked field (`UNMASKED`): a plain table makes no new token, so a bank statement,
registers, payroll, orderbook or GST file no profile reads stays E807.

Masking keeps its rules (docs/diligence.md, "Masking"): fin does not know what a plain table's
columns hold, so it makes no new token, but a cell or header that is a value masked elsewhere (a
customer, vendor, employee or user, whatever kind it was masked as) is stored as its token, and a
known bank account number in a text cell as its token. Plain tables never feed statements,
metrics, checks or reconciliations; they are read with `fin sql` (`SELECT * FROM plain.<table>`)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DuplicateFile, LayoutUnknown
from fin.audit.logger import Run
from fin.db.conn import connect, transaction, utcnow
from fin.db.rows import insert_rows
from fin.diligence.bank_mask import mask_text
from fin.diligence.loading import Loaded, archive_copy
from fin.diligence.mask import Masker
from fin.findings import record
from fin.ingest_read import sha256_of
from fin.paths import company_db_path
from fin.plain.read import ROW, Mask, Sheet, identifier, read_tables, unique

TABLE = "table"
SCHEMA = "plain"
NO_PROFILE = "no_profile"
UNMASKED = ("trial_balance", "ledger_vouchers", "fixed_assets", "stock")


def masking(con: duckdb.DuckDBPyConnection) -> Mask:
    """A text as its token when it is a known masked value, with known account numbers in it as
    their tokens; otherwise as it is."""
    masker = Masker(con, "")
    accounts = masker.accounts()

    def mask(text: str) -> str:
        return masker.known(text) or (mask_text(text, accounts) if accounts else text)

    return mask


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
            "columns": [{"name": c.name, "header": c.header, "type": c.type} for c in t.columns],
            "rows": len(t.rows),
        }
        for name, t in zip(_names(path, tables, taken), tables, strict=True)
    ]


def format_plan(path: Path, tables: list[dict[str, Any]]) -> list[str]:
    """`plan` as lines: each table with its rows and its columns' names and types."""
    lines = [f"{path.name} read as plain tables:"]
    for t in tables:
        sheet = f" (sheet {t['sheet']!r}, header row {t['header_row']})" if t["sheet"] else ""
        lines.append(f"  {t['table']}: {t['rows']} rows{sheet}")
        lines += [f"    {c['name']} {c['type']}" for c in t["columns"]]
    return lines


def _create(con: duckdb.DuckDBPyConnection, file_id: int, name: str, table: Sheet) -> None:
    typed = [f'"{c.name}" {c.type}' for c in table.columns]
    columns = ", ".join([f"{ROW} INTEGER NOT NULL", *typed])
    con.execute(f'CREATE TABLE {SCHEMA}."{name}" ({columns})')
    if table.rows:
        names = ", ".join([ROW, *(f'"{c.name}"' for c in table.columns)])
        insert_rows(con, f'{SCHEMA}."{name}"', [[n, *values] for n, values in table.rows], names)
    con.execute(
        "INSERT INTO table_sheets (table_name, file_id, sheet, header_row, column_count, "
        "row_count) VALUES (?, ?, ?, ?, ?, ?)",
        [name, file_id, table.sheet, table.header_row, len(table.columns), len(table.rows)],
    )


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
    masked field, the file as plain tables with a `no_profile` finding naming the proposal step.
    `file`: (company, path, kind)."""
    company, path, kind = file
    try:
        return load()
    except LayoutUnknown as exc:
        if kind not in UNMASKED or not (exc.context or {}).get("kind"):
            raise
        return load_table(run, company, path, exc)


def load_table(run: Run, company: str, path: Path, why: LayoutUnknown | None = None) -> Loaded:
    """Load `path` as plain tables; what it stored. `why`: the E807 of a source file no profile
    reads, recorded as a finding in the same transaction. E101, E102, E105, E204."""
    db = company_db_path(run.root, company)
    sha256 = sha256_of(path)
    with connect(db) as con:
        earlier = con.execute(
            "SELECT file_id FROM table_files WHERE sha256 = ?", [sha256]
        ).fetchone()
        mask = masking(con)
    if earlier is not None:
        raise DuplicateFile(f"{path.name}: already loaded as table load {earlier[0]} (same sha256)")
    tables = read_tables(path, mask)
    archive = archive_copy(run, company, path, sha256)
    with connect(db, write=True) as con, run.holding(), transaction(con):
        [(file_id,)] = con.execute(
            "INSERT INTO table_files (file_name, sha256, archive_path, run_id, loaded_at) "
            "VALUES (?, ?, ?, ?, ?) RETURNING file_id",
            [path.name, sha256, archive, run.run_id, utcnow()],
        ).fetchall()
        taken = {n for (n,) in con.execute("SELECT table_name FROM table_sheets").fetchall()}
        names = _names(path, tables, taken)
        for name, table in zip(names, tables, strict=True):
            _create(con, file_id, name, table)
        if why is not None:
            where = f"other_sha256 = ? AND check_name = '{NO_PROFILE}'"
            record(run, company, con, [_no_profile(path, sha256, why)], where, [sha256])
    lines = [f"loaded as table load {file_id}: {len(tables)} tables"] + [
        f"{SCHEMA}.{name}: {len(t.rows)} rows, {len(t.columns)} columns"
        + (f" (sheet {t.sheet!r})" if t.sheet is not None else "")
        + (f", header row {t.header_row}" if t.header_row > 1 else "")
        for name, t in zip(names, tables, strict=True)
    ]
    if why is not None:
        lines.append(f"finding: {why.message} (`fin findings list {company}`)")
    run.loaded += 1
    run.event(
        "ingest",
        "; ".join(lines),
        file=f"{company}/{path.name}",
        context={"table_load": file_id, "kind": TABLE, "tables": names, "archive": archive},
    )
    return Loaded(file_id, None, lines)

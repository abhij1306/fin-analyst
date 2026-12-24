"""Creating the databases from their schema files (docs/product.md §10).

Each database kind has one schema file (several for `company`: tables, metric views, diligence
tables, diligence views, diligence source files, views on the registers, the rebuilt statements'
ledgers) in `schema/`, holding its final tables and views: `audit` for `shared/audit.duckdb`,
`dictionary` for `shared/dictionary.duckdb`, `company` for each `companies/<company>.duckdb`. A
database is created from its file once, when it does not exist yet. To change a table, edit its
file (docs/development.md): there are no migration files and no version numbers.

`refresh_views` (`fin views refresh`, which `fin update` runs) brings an existing database up to
the schema files, in one transaction: it creates the tables and adds the columns it lacks
(`fin.db.tables`), drops every view and macro and creates them again, then installs the saved
metrics. A database whose stamp differs from the schema files on disk is refreshed by
`ensure_database`, so the next command that opens it reads the current ones (reading R30); it is
backed up first when its tables change. A
company database's `rule_values` (the playbook rules' values its views read) is brought up to the
playbook when it is made, refreshed or opened (`fin.playbook.values`, `fin.db.conn.connect`).
"""

import hashlib
import json
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from functools import cache, lru_cache
from pathlib import Path

import duckdb

from fin.audit.errors import (
    DataFolderNotWritable,
    FinError,
    SchemaFailed,
    ViewRefreshFailed,
)
from fin.backup import copy_into
from fin.db import tables
from fin.db.conn import connect, file_marker, own_write, transaction, utcnow
from fin.paths import audit_db_path, backups_dir, companies_dir, company_db_path, dictionary_db_path

SCHEMA_DIR = Path(__file__).parent / "schema"

SCHEMA_FILES = {
    "audit": ["audit.sql"],
    "dictionary": [
        "dictionary.sql",
        "dictionary_saved_metrics.sql",
        "dictionary_saved_checks.sql",
        "dictionary_measures.sql",
        "dictionary_templates.sql",
    ],
    "company": [
        "company.sql",
        "company_views.sql",
        "company_saved_metrics.sql",
        "company_metric_definitions.sql",
        "company_metric_inputs.sql",
        "restatements.sql",
        "company_metrics.sql",
        "evidence.sql",
        "diligence.sql",
        "diligence_views.sql",
        "sources.sql",
        "reconciliations.sql",
        "customer_links.sql",
        "diligence_analytics.sql",
        "diligence_split_views.sql",
        "diligence_retention.sql",
        "customer_profile.sql",
        "fdd_contracts.sql",
        "fdd_bsheet.sql",
        "fdd_fixed_assets.sql",
        "fdd_inquiries.sql",
        "fdd_requests.sql",
        "fdd_orderbook.sql",
        "fdd_gst.sql",
        "fdd_disclosures.sql",
        "fdd_netdebt.sql",
        "diligence_nwc.sql",
        "forensic.sql",
        "company_saved_checks.sql",
        "fdd_findings.sql",
        "intake.sql",
        "rebuilt.sql",
        "diligence_margins.sql",
        "diligence_halves.sql",
        "reference.sql",
        "claims.sql",
        "headcount.sql",
        "databook.sql",
        "operating.sql",
        "plain.sql",
        "source_current.sql",
        "receivables.sql",
        "working_capital_checks.sql",
        "fdd_qoe_checks.sql",
    ],
}


def all_databases(root: Path) -> list[Path]:
    """Every database file in the data folder that exists: the shared ones and each company's."""
    shared = [audit_db_path(root), dictionary_db_path(root)]
    found = shared + sorted(companies_dir(root).glob("*.duckdb"))
    return [path for path in found if path.is_file()]


_DEFINED = ("VIEW", "MACRO", "FUNCTION")
_VIEWS = "SELECT view_name FROM duckdb_views() WHERE NOT internal AND schema_name = 'main'"
_MACROS = """
SELECT DISTINCT function_name, function_type FROM duckdb_functions()
WHERE NOT internal AND schema_name = 'main' AND function_type IN ('macro', 'table_macro')
"""
STAMP = "fin_views_sha256"
_MADE = """
SELECT c.table_name, c.column_name, c.data_type FROM duckdb_columns() c
JOIN duckdb_views() v ON v.database_name = c.database_name AND v.schema_name = c.schema_name
    AND v.view_name = c.table_name
WHERE NOT v.internal AND v.database_name = current_database() AND v.schema_name = 'main'
UNION ALL
SELECT function_name, CAST(parameters AS VARCHAR), function_type FROM duckdb_functions()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
    AND function_type IN ('macro', 'table_macro') AND function_name <> ?
ORDER BY ALL
"""
_checked: dict[str, tuple[str, tuple[object, ...]]] = {}
IN_MEMORY = Path(":memory:")


def schema_texts(kind: str) -> list[str]:
    """The schema files of `kind`, in order. E503 when one cannot be read."""
    texts = []
    for name in SCHEMA_FILES[kind]:
        try:
            texts.append((SCHEMA_DIR / name).read_text(encoding="utf-8"))
        except OSError as exc:
            raise SchemaFailed(f"cannot read the schema file {SCHEMA_DIR / name}: {exc}") from exc
    return texts


@lru_cache(maxsize=8)
def _wanted(texts: tuple[str, ...]) -> tables.Tables:
    """The tables the schema files `texts` make."""
    with connect(IN_MEMORY, write=True) as con:
        for statement in _statements(texts):
            if _defined(statement) is None:
                con.execute(statement)
        return tables.read(con)


def lacks(con: duckdb.DuckDBPyConnection, kind: str) -> tables.Behind:
    """What the tables of the open database lack compared with the schema files of `kind`."""
    return tables.behind(tables.read(con), _wanted(tuple(schema_texts(kind))))


def _bring_tables(con: duckdb.DuckDBPyConnection, kind: str) -> list[str]:
    """Create the tables and add the columns the open database lacks, in the caller's
    transaction; what fin could not change by itself."""
    found = lacks(con, kind)
    texts = tuple(schema_texts(kind))
    made = {}
    for statement in _statements(texts):
        what, name = _created(statement) or ("", "")
        if what == "TABLE":
            made[name] = statement
        elif what == "SEQUENCE":
            con.execute(statement.replace("SEQUENCE", "SEQUENCE IF NOT EXISTS", 1))
    tables.add(con, found, _wanted(texts), made)
    return found.manual


def _create(con: duckdb.DuckDBPyConnection, texts: list[str]) -> None:
    con.execute("BEGIN TRANSACTION")
    for text in texts:
        con.execute(text)
    con.execute("COMMIT")


@contextmanager
def in_memory(
    kind: str, views: tuple[str, ...] | None = None
) -> Iterator[duckdb.DuckDBPyConnection]:
    """An empty database of `kind` in memory, made from its schema files; with `views`, only
    those views and macros are created (in schema order, each after the ones it reads), so a
    reader of one view does not pay for binding them all. A company database holds fin's default
    rule values and the default calendar (`fin.periods`, April years)."""
    statements = _statements(tuple(schema_texts(kind)))
    if views is not None:
        statements = tuple(s for s in statements if _defined(s) in (None, *views))
    with connect(IN_MEMORY, write=True) as con:
        _create(con, list(statements))
        if kind == "company":
            from fin import periods
            from fin.playbook.values import resolved, write

            write(con, resolved(con, None, "memory"))
            periods.rewrite(con, periods.Calendar(periods.DEFAULT_START_MONTH, []))
        yield con


def views_sha256(kind: str) -> str:
    """The sha256 of the schema files of `kind` on disk. Read again only when a file's size or
    modification time changed."""
    return _sha256(kind, _file_stats(kind))


def _file_stats(kind: str) -> tuple[tuple[int, int] | None, ...]:
    stats: list[tuple[int, int] | None] = []
    for name in SCHEMA_FILES[kind]:
        try:
            found = (SCHEMA_DIR / name).stat()
        except OSError:
            stats.append(None)
            continue
        stats.append((found.st_size, found.st_mtime_ns))
    return tuple(stats)


@lru_cache(maxsize=8)
def _sha256(kind: str, stats: tuple[tuple[int, int] | None, ...]) -> str:
    return hashlib.sha256("\n;\n".join(schema_texts(kind)).encode("utf-8")).hexdigest()


def stamp(con: duckdb.DuckDBPyConnection, kind: str) -> None:
    """Record in the open database which schema files made its views and what fin made of them: a
    macro returning `views_sha256` and the digest of its views' columns and its macros' parameters
    as DuckDB's catalogue holds them (no view is bound to read them; the catalogue's view SQL is
    not used, as DuckDB writes it in no fixed order). Views and macros hold no data, so neither
    does this. Call it after every change fin makes to a view or macro, in the same
    transaction."""
    con.execute(f"CREATE OR REPLACE MACRO {STAMP}() AS '{_stamp_of(con, kind)}'")


def _stamp_of(con: duckdb.DuckDBPyConnection, kind: str) -> str:
    rows = con.execute(_MADE, [STAMP]).fetchall()
    made = hashlib.sha256(json.dumps(rows, default=str).encode("utf-8")).hexdigest()
    return f"{views_sha256(kind)}:{made}"


def views_behind(con: duckdb.DuckDBPyConnection, kind: str) -> bool:
    """True if the views and macros of the open database were not made from the schema files on
    disk (a changed formula with the same columns too), or a view or macro was dropped or added,
    or a view's columns changed, outside fin: its stamp, written in the transaction that changes
    them, differs. Read from the files and the catalogue each time, so a process started before
    an update compares against the files after it."""
    try:
        [(found,)] = con.execute(f"SELECT {STAMP}()").fetchall()
    except duckdb.CatalogException:
        return True
    return found != _stamp_of(con, kind)


def view_statements(kind: str) -> tuple[str, ...]:
    """The statements of the schema files of `kind` that create a view or a macro, in order."""
    statements = _statements(tuple(schema_texts(kind)))
    return tuple(s for s in statements if _defined(s) is not None)


@cache
def _statements(texts: tuple[str, ...]) -> tuple[str, ...]:
    """Every statement of `texts`, in order."""
    with connect(IN_MEMORY, write=True) as con:
        return tuple(s.query for text in texts for s in con.extract_statements(text))


def _defined(statement: str) -> str | None:
    """The name of the view or macro `statement` creates, else None."""
    what, name = _created(statement) or ("", "")
    return name if what in _DEFINED else None


def _created(statement: str) -> tuple[str, str] | None:
    """What `statement` creates (after its leading comments) and its name: ("TABLE", "facts");
    None for any other statement."""
    text = statement.lstrip()
    while text.startswith(("--", "/*")):
        end = text.find("\n") if text.startswith("--") else text.find("*/") + 1
        if end <= 0:
            return None
        text = text[end + 1 :].lstrip()
    words = text.split(None, 5)
    if not words or words[0].upper() != "CREATE":
        return None
    at = 3 if [w.upper() for w in words[1:3]] == ["OR", "REPLACE"] else 1
    if len(words) <= at + 1:
        return None
    return words[at].upper(), words[at + 1].split("(")[0]


def refresh_views(path: Path, kind: str = "company") -> int:
    """Bring the database at `path` up to the schema files of `kind` in one transaction: create
    the tables and add the columns it lacks (`fin.db.tables`), drop every view and macro and create
    them again, then install the saved metrics (a company database).
    Returns how many views and macros were created. E508 when a statement fails or a saved metric no
    longer compiles (rolled back, nothing changed). The caller backs the file up first."""
    statements = view_statements(kind)
    manual: list[str] = []
    with connect(path, write=True) as con:
        try:
            with transaction(con):
                for (name,) in con.execute(_VIEWS).fetchall():
                    con.execute(f'DROP VIEW IF EXISTS "{name}"')
                for name, kind_of in con.execute(_MACROS).fetchall():
                    table = "TABLE " if kind_of == "table_macro" else ""
                    con.execute(f'DROP MACRO {table}IF EXISTS "{name}"')
                manual = _bring_tables(con, kind)
                for statement in statements:
                    con.execute(statement)
                if kind == "company":
                    from fin.metrics.saved import install

                    install(con, path)
                stamp(con, kind)
        except duckdb.Error as exc:
            cause = "; ".join([" ".join(str(exc).split())[:300], *manual])
            raise ViewRefreshFailed(
                f"{path.name}: re-creating its views failed ({cause}); rolled back, nothing changed"
            ) from exc
        except FinError as exc:
            raise ViewRefreshFailed(
                f"{path.name}: {exc.code} {exc.message}; rolled back, nothing changed"
            ) from exc
    if kind == "company":
        _rule_values(path)
    return len(statements)


def _rule_values(path: Path) -> None:
    """Bring the company database's `rule_values` up to the playbook (fin.playbook.values) after it
    is made or its views refreshed; E712 when playbook.toml cannot be read. Opening an existing
    database does the same in `fin.db.conn.connect`, where an unreadable playbook leaves the values
    as last written (reading R57)."""
    from fin.playbook.values import sync

    sync(path)


def current_views(path: Path, kind: str = "company") -> None:
    """Check the existing database at `path` before a command reads it: when it was made from other
    schema files, bring it up to these (`refresh_views`; E508 when that fails, nothing changed),
    after a backup to `backups/<time>-schema/` when its tables change.
    Checked once per state: a database file this process found current is not opened again
    until the file or a schema file changes (`fin.db.conn.file_marker`, `views_sha256`), or while
    the only change since is a write of this process (`fin.db.conn.own_write`): fin changes a view
    or macro only with its stamp, and `fin sql --write` refuses schema statements."""
    key = str(path.resolve())
    state = (views_sha256(kind), file_marker(path))
    own = own_write(path)
    if own is not None and own[1] == state[1] and _checked.get(key) == (state[0], own[0]):
        _checked[key] = state
    if _checked.get(key) == state:
        return
    with connect(path) as con:
        behind = views_behind(con, kind)
        lacking = lacks(con, kind) if behind else None
    if lacking is not None and lacking != tables.Behind([], [], [], lacking.manual):
        root = path.parents[1]
        copy_into(backups_dir(root) / f"{utcnow():%Y%m%dT%H%M%SZ}-schema", root, path)
    if behind:
        refresh_views(path, kind)
    _checked[key] = state


def ensure_database(path: Path, kind: str) -> bool:
    """Create `path` from its schema file(s) if it does not exist (returns True). An existing file
    is checked and brought up to the schema files when it was made from others
    (`current_views`; E508 when that fails). Raises E503 if a
    schema file cannot be read (before the file is made) or creating it fails (the half-made file is
    removed). E003 when its folder cannot be made or the half-made file removed."""
    if path.exists():
        current_views(path, kind)
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot create {path.parent}: {exc}") from exc
    texts = schema_texts(kind)
    try:
        with connect(path, write=True) as con:
            _create(con, texts)
            with transaction(con):
                if kind == "company":
                    from fin import periods
                    from fin.metrics.saved import install

                    install(con, path)
                    calendar = periods.stale(con, path)
                    if calendar is not None:
                        periods.rewrite(con, calendar)
                stamp(con, kind)
    except duckdb.Error as exc:
        remove_database(path)
        cause = " ".join(str(exc).split())
        raise SchemaFailed(f"{path.name}: creating the {kind} database failed ({cause})") from exc
    except FinError:
        remove_database(path)
        raise
    if kind == "company":
        _rule_values(path)
    return True


@contextmanager
def kept_open(root: Path, companies: list[str]) -> Iterator[None]:
    """For a command that only reads: the dictionary and each company database that exists,
    checked (`current_views`) and held open read-only for the block, so every `connect` to one in
    the block shares the open file instead of opening it and bringing its rule values up to the
    playbook again. Nothing in the block may write to them."""
    databases = [(dictionary_db_path(root), "dictionary")]
    databases += [(company_db_path(root, name), "company") for name in companies]
    with ExitStack() as stack:
        for path, kind in databases:
            if path.is_file():
                current_views(path, kind)
                stack.enter_context(connect(path))
        yield


def remove_database(path: Path) -> None:
    """Delete a database file and its WAL file. E003 when that fails."""
    for stale in (path, path.with_name(path.name + ".wal")):
        try:
            stale.unlink(missing_ok=True)
        except OSError as exc:
            raise DataFolderNotWritable(f"cannot remove {stale}: {exc}") from exc

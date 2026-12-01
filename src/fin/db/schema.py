"""Creating the databases from their schema files (docs/product.md §10).

Each database kind has one schema file (several for `company`: tables, metric views, diligence
tables, diligence views, diligence source files, views on the registers, the rebuilt
statements' ledgers) in `schema/`, holding its final tables and views: `audit` for
`shared/audit.duckdb`, `dictionary` for `shared/dictionary.duckdb`, `analytics` for
`shared/analytics.duckdb`, `company` for each `companies/<company>.duckdb`. A
database is created from its file once, when it does not exist yet. There are no migrations: to
change a table, edit its file and re-create the data folder (docs/development.md).

Views and macros hold no data, so a changed one reaches an existing database without that:
`refresh_views` (`fin views refresh`, which `fin update` runs) drops every view and macro of
the database and creates them again from the schema files, then installs the saved metrics, in one
transaction. A database whose tables differ from the schema files is still refused (E002). One whose
tables match but whose views or macros differ from the schema files on disk is refreshed by
`ensure_database`, so the next command that opens it reads the current views (reading R30). A
company database's `rule_values` (the playbook rules' values its views read) is brought up to the
playbook when it is made, refreshed or opened (`fin.playbook.values`, `fin.db.conn.connect`).
"""

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache, lru_cache
from pathlib import Path

import duckdb

from fin.audit.errors import (
    DataFolderNotWritable,
    DependencyVersionMismatch,
    FinError,
    SchemaFailed,
    ViewRefreshFailed,
)
from fin.db.conn import connect, file_marker, transaction
from fin.paths import analytics_db_path, audit_db_path, companies_dir, dictionary_db_path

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
    "analytics": ["analytics.sql"],
    "company": [
        "company.sql",
        "company_views.sql",
        "company_saved_metrics.sql",
        "company_metric_definitions.sql",
        "company_metric_inputs.sql",
        "company_metrics.sql",
        "evidence.sql",
        "diligence.sql",
        "diligence_views.sql",
        "sources.sql",
        "reconciliations.sql",
        "sources_views.sql",
        "customer_links.sql",
        "diligence_analytics.sql",
        "diligence_split_views.sql",
        "diligence_retention.sql",
        "customer_profile.sql",
        "diligence_nwc.sql",
        "fdd_contracts.sql",
        "fdd_bsheet.sql",
        "fdd_fixed_assets.sql",
        "fdd_qoe_checks.sql",
        "fdd_inquiries.sql",
        "fdd_requests.sql",
        "fdd_orderbook.sql",
        "fdd_gst.sql",
        "fdd_disclosures.sql",
        "fdd_netdebt.sql",
        "forensic.sql",
        "company_saved_checks.sql",
        "fdd_findings.sql",
        "dataroom.sql",
        "rebuilt.sql",
        "diligence_margins.sql",
        "diligence_halves.sql",
        "reference.sql",
        "claims.sql",
        "headcount.sql",
        "databook.sql",
        "operating.sql",
    ],
}


def all_databases(root: Path) -> list[Path]:
    """Every database file in the data folder that exists: the shared ones and each company's."""
    shared = [audit_db_path(root), dictionary_db_path(root), analytics_db_path(root)]
    found = shared + sorted(companies_dir(root).glob("*.duckdb"))
    return [path for path in found if path.is_file()]


SHAPE = """
WITH t AS (
    SELECT table_name FROM duckdb_tables()
    WHERE database_name = current_database() AND schema_name = 'main' AND NOT internal
)
SELECT c.table_name, c.column_name FROM duckdb_columns() c
WHERE c.database_name = current_database() AND c.schema_name = 'main'
    AND c.table_name IN (SELECT table_name FROM t)
UNION SELECT table_name, NULL FROM t
"""
_DEFINED = ("VIEW", "MACRO", "FUNCTION")
_VIEWS = "SELECT view_name FROM duckdb_views() WHERE NOT internal AND schema_name = 'main'"
_MACROS = """
SELECT DISTINCT function_name, function_type FROM duckdb_functions()
WHERE NOT internal AND schema_name = 'main' AND function_type IN ('macro', 'table_macro')
"""
STAMP = "fin_views_sha256"
STORED_STAMP = "fin_stored_sha256"
_STORED = re.compile(
    r"^CREATE OR REPLACE TABLE (\w+) AS SELECT \* FROM \1_query WITH NO DATA;", re.MULTILINE
)
_MADE = """
SELECT c.table_name, c.column_name, c.data_type FROM duckdb_columns() c
JOIN duckdb_views() v ON v.database_name = c.database_name AND v.schema_name = c.schema_name
    AND v.view_name = c.table_name
WHERE NOT v.internal AND v.database_name = current_database() AND v.schema_name = 'main'
UNION ALL
SELECT c.table_name, c.column_name, c.data_type FROM duckdb_columns() c
WHERE c.database_name = current_database() AND c.schema_name = 'main'
    AND list_contains($stored, c.table_name)
UNION ALL
SELECT function_name, CAST(parameters AS VARCHAR), function_type FROM duckdb_functions()
WHERE NOT internal AND database_name = current_database() AND schema_name = 'main'
    AND function_type IN ('macro', 'table_macro') AND NOT list_contains($stamps, function_name)
ORDER BY ALL
"""
_checked: dict[str, tuple[str, tuple[object, ...]]] = {}


def schema_texts(kind: str) -> list[str]:
    """The schema files of `kind`, in order. E503 when one cannot be read."""
    texts = []
    for name in SCHEMA_FILES[kind]:
        try:
            texts.append((SCHEMA_DIR / name).read_text(encoding="utf-8"))
        except OSError as exc:
            raise SchemaFailed(f"cannot read the schema file {SCHEMA_DIR / name}: {exc}") from exc
    return texts


def _create(con: duckdb.DuckDBPyConnection, texts: list[str]) -> None:
    con.execute("BEGIN TRANSACTION")
    for text in texts:
        con.execute(text)
    con.execute("COMMIT")


def shape(con: duckdb.DuckDBPyConnection) -> frozenset[tuple[str, str | None]]:
    """The tables of the open database, with their columns (DuckDB's catalogue: the
    information_schema binds every view to list its columns)."""
    return frozenset(con.execute(SHAPE).fetchall())


def expected_shape(kind: str) -> frozenset[tuple[str, str | None]]:
    """The tables and their columns of a database just created from the schema files of
    `kind`."""
    return _expected(_statements(tuple(schema_texts(kind))))


@cache
def _expected(statements: tuple[str, ...]) -> frozenset[tuple[str, str | None]]:
    """The tables of a database made in memory from the `statements` that create no view or
    macro, once per process. Views are left out: creating one binds every view under it, and the
    company views took several seconds."""
    with connect(Path(":memory:"), write=True) as con:
        _create(con, [s for s in statements if _defined(s) is None])
        return shape(con)


@contextmanager
def in_memory(
    kind: str, views: tuple[str, ...] | None = None
) -> Iterator[duckdb.DuckDBPyConnection]:
    """An empty database of `kind` in memory, made from its schema files; with `views`, only
    those views and macros are created (in schema order, each after the ones it reads), so a
    reader of one view does not pay for binding them all. A stored table is a view of its query
    here: nothing fills an in-memory database (`fin.db.stored`)."""
    statements = _statements(tuple(schema_texts(kind)))
    if views is not None:
        statements = tuple(s for s in statements if _defined(s) in (None, *views))
    statements = tuple(_live(s) for s in statements)
    with connect(Path(":memory:"), write=True) as con:
        _create(con, list(statements))
        if kind == "company":
            from fin.playbook.values import resolved, write

            write(con, resolved(con, None, "memory"))
        yield con


def _live(statement: str) -> str:
    """A stored table's statement as a view of its query; any other statement as it is."""
    if not _is_stored(statement):
        return statement
    name = _defined(statement)
    return f"CREATE VIEW {name} AS SELECT * FROM {name}_query"  # noqa: S608


def is_old_format(con: duckdb.DuckDBPyConnection, kind: str) -> bool:
    """True if the open database was made by an older fin: it lacks a table or a table column its
    schema files create (extra ones are fine)."""
    return not expected_shape(kind) <= shape(con)


def views_sha256(kind: str) -> str:
    """The sha256 of the schema files of `kind` on disk (a changed table also changes it, and is
    E002 anyway). Read again only when a file's size or modification time changed."""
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
    params = {"stored": list(stored_tables(kind)), "stamps": [STAMP, STORED_STAMP]}
    rows = con.execute(_MADE, params).fetchall()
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


def old_format_error(path: Path) -> DependencyVersionMismatch:
    return DependencyVersionMismatch(
        f"{path.name} was made by an older fin; move the data folder away and re-create it with "
        "`uv run fin init`"
    )


def view_statements(kind: str) -> tuple[str, ...]:
    """The statements of the schema files of `kind` that create a view, a macro or a stored table,
    in order."""
    statements = _statements(tuple(schema_texts(kind)))
    return tuple(s for s in statements if _defined(s) is not None)


@cache
def stored_tables(kind: str) -> tuple[str, ...]:
    """The stored tables of `kind` (`CREATE OR REPLACE TABLE <name> AS SELECT * FROM
    <name>_query WITH NO DATA`), in schema order: derived rows `fin.db.stored` fills, made and
    dropped with the views."""
    return tuple(n for text in schema_texts(kind) for n in _STORED.findall(text))


@cache
def _statements(texts: tuple[str, ...]) -> tuple[str, ...]:
    """Every statement of `texts`, in order."""
    with connect(Path(":memory:"), write=True) as con:
        return tuple(s.query for text in texts for s in con.extract_statements(text))


def _head(statement: str) -> list[str]:
    """The first words of `statement` after its leading comments (none for a statement that is
    all comment)."""
    text = statement.lstrip()
    while text.startswith(("--", "/*")):
        end = text.find("\n") if text.startswith("--") else text.find("*/") + 1
        if end <= 0:
            return []
        text = text[end + 1 :].lstrip()
    return text.split(None, 5)


def _defined(statement: str) -> str | None:
    """The name of the view, macro or stored table `statement` creates, else None."""
    words = _head(statement)
    upper = [w.upper() for w in words]
    if not upper or upper[0] != "CREATE":
        return None
    at = 3 if upper[1:3] == ["OR", "REPLACE"] else 1
    if len(words) <= at + 1 or not (upper[at] in _DEFINED or _is_stored(statement)):
        return None
    return words[at + 1].split("(")[0]


def _is_stored(statement: str) -> bool:
    """Whether `statement` makes a stored table: `CREATE OR REPLACE TABLE`, which no table that
    holds what fin loads uses."""
    return [w.upper() for w in _head(statement)[:4]] == ["CREATE", "OR", "REPLACE", "TABLE"]


def refresh_views(path: Path, kind: str = "company") -> int:
    """Drop every view and macro of the database at `path` and create them again from the schema
    files of `kind`, then install the saved metrics (a company database), in one transaction.
    Returns how many views and macros were created. E002 when its tables differ from the schema
    files; E508 when a statement fails or a saved metric no longer compiles (rolled back, nothing
    changed). The caller backs the file up first."""
    statements = view_statements(kind)
    with connect(path, write=True) as con:
        if is_old_format(con, kind):
            raise old_format_error(path)
        try:
            with transaction(con):
                for (name,) in con.execute(_VIEWS).fetchall():
                    con.execute(f'DROP VIEW IF EXISTS "{name}"')
                for name, kind_of in con.execute(_MACROS).fetchall():
                    table = "TABLE " if kind_of == "table_macro" else ""
                    con.execute(f'DROP MACRO {table}IF EXISTS "{name}"')
                for statement in statements:
                    con.execute(statement)
                if kind == "company":
                    from fin.metrics.saved import install

                    install(con, path)
                stamp(con, kind)
        except duckdb.Error as exc:
            cause = " ".join(str(exc).split())[:300]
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
    """Check the existing database at `path` before a command reads it: E002 when its tables differ
    from the schema files; when its views were made from other schema files, re-create them
    (`refresh_views`; E508 when that fails, nothing changed). Checked once per state: a database
    file this process found current is not opened again until the file or a schema file changes
    (`fin.db.conn.file_marker`, `views_sha256`)."""
    key = str(path.resolve())
    state = (views_sha256(kind), file_marker(path))
    if _checked.get(key) == state:
        return
    with connect(path) as con:
        if is_old_format(con, kind):
            raise old_format_error(path)
        behind = views_behind(con, kind)
    if behind:
        refresh_views(path, kind)
    _checked[key] = state


def ensure_database(path: Path, kind: str) -> bool:
    """Create `path` from its schema file(s) if it does not exist (returns True). An existing file
    is checked: E002 when its tables differ from the schema files (re-create the data folder); when
    only its views or macros differ, they are re-created (`refresh_views`, one transaction, no
    data touched; E508 when that fails). Raises E503 if a schema file cannot be read (before the
    file is made) or creating it fails (the half-made file is removed). E003 when its folder cannot
    be made or the half-made file removed."""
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
                    from fin.metrics.saved import install

                    install(con, path)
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
        _fill_stored(path)
    return True


def _fill_stored(path: Path) -> None:
    """Fill a new company database's stored tables (`fin.db.stored`), so it starts current and a
    later read-only command writes nothing to it."""
    from fin.db import stored

    with connect(path, write=True) as con:
        if stored.state(con) == "stale":
            stored.fill(con)


def remove_database(path: Path) -> None:
    """Delete a database file and its WAL file. E003 when that fails."""
    for stale in (path, path.with_name(path.name + ".wal")):
        try:
            stale.unlink(missing_ok=True)
        except OSError as exc:
            raise DataFolderNotWritable(f"cannot remove {stale}: {exc}") from exc

"""The rule values a company database holds (SPEC-23 row 4).

Views cannot read playbook.toml, so fin writes each rule's value for the company, with the playbook
entry it came from and its source, into the table `rule_values` of the company's database: when the
database is made, when its views are refreshed, after every playbook change, and whenever a
connection opens it that no other connection of the process holds (`fin.db.conn.connect` asks
`stale`) and the values differ from the playbook's, so a hand edit, an engagement opened or any
reader (`fin sql` too) meets the rules in force. A playbook.toml that cannot be read leaves the
values as last written on that path (reading R57); the commands that read the playbook raise E712
themselves. The table holds no decision of its own: it is re-written from playbook.toml (no backup,
like a view), and `fin sql --write` refuses it (E505). A database outside a data folder (a test's)
holds fin's defaults. Python code that holds only a connection reads a value with `read`; code with
the data folder reads `fin.playbook.rule`, which gives the same value.
"""

from decimal import Decimal
from pathlib import Path
from typing import cast

import duckdb

from fin.audit.errors import PlaybookUnreadable
from fin.db.conn import connect, transaction
from fin.paths import companies_dir
from fin.playbook.resolve import DEFAULT, Resolved, engagement_in_force, resolve
from fin.playbook.rules import RULES, format_value, known_rule, parse_value
from fin.playbook.store import read_entries

Row = tuple[str, str | None, str | None, str]


def location(path: Path) -> tuple[Path | None, str]:
    """The data folder and company of a company database: `<root>/companies/<company>.duckdb`.
    A database anywhere else has no data folder (None)."""
    root = path.parent.parent
    return (root if path.parent == companies_dir(root) else None), path.stem


def resolved(con: duckdb.DuckDBPyConnection, root: Path | None, company: str) -> list[Resolved]:
    """Every rule's value for the company under the engagement whose rules are in force (read from
    `con`, `engagement_in_force`); fin's defaults without a data folder. E712 when playbook.toml
    cannot be read."""
    if root is None:
        return [Resolved(name, rule.default, None, DEFAULT) for name, rule in RULES.items()]
    engagement = engagement_in_force(con)
    entries = read_entries(root)
    return [resolve(entries, name, company, engagement) for name in RULES]


def _rows(found: list[Resolved]) -> list[Row]:
    return sorted(
        (r.rule, None if r.value is None else format_value(r.value), r.entry, r.source)
        for r in found
    )


def _current(con: duckdb.DuckDBPyConnection) -> list[Row]:
    return [tuple(row) for row in con.execute("SELECT * FROM rule_values ORDER BY rule").fetchall()]


def write(con: duckdb.DuckDBPyConnection, found: list[Resolved]) -> None:
    """Replace the table's rows with these values (in the caller's transaction)."""
    con.execute("DELETE FROM rule_values")
    con.executemany("INSERT INTO rule_values VALUES (?, ?, ?, ?)", _rows(found))


def stale(con: duckdb.DuckDBPyConnection, path: Path) -> list[Resolved] | None:
    """The values to write when the company database at `path` (`con`) holds others; None when
    they agree, it is outside a data folder, it has no `rule_values` yet (being made) or
    playbook.toml cannot be read (R57)."""
    root, company = location(path)
    if root is None:
        return None
    try:
        wanted = resolved(con, root, company)
        same = _current(con) == _rows(wanted)
    except (PlaybookUnreadable, duckdb.CatalogException):
        return None
    return None if same else wanted


def sync(path: Path) -> bool:
    """Write the playbook's values into the company database at `path` when they differ from what
    it holds; True when it wrote. E712 when playbook.toml cannot be read."""
    root, company = location(path)
    with connect(path, rules=False) as con:
        wanted = resolved(con, root, company)
        if _current(con) == _rows(wanted):
            return False
    with connect(path, write=True, rules=False) as con, transaction(con):
        write(con, wanted)
    return True


def sync_all(root: Path) -> list[str]:
    """`sync` every company database of the data folder (after a playbook change); the companies
    whose values changed."""
    return [path.stem for path in sorted(companies_dir(root).glob("*.duckdb")) if sync(path)]


def read(con: duckdb.DuckDBPyConnection, name: str) -> Resolved:
    """The value of rule `name` the open company database holds, with its source. E710 for an
    unknown rule; E712 when the database holds no value for it (`fin views refresh` writes it)."""
    known_rule(name)
    row = con.execute(
        "SELECT value, entry, source FROM rule_values WHERE rule = ?", [name]
    ).fetchone()
    if row is None:
        raise PlaybookUnreadable(
            f"the company database holds no value for rule {name}; run `fin views refresh`"
        ).with_context(rule=name)
    value, entry, source = row
    return Resolved(name, None if value is None else parse_value(name, value), entry, source)


def query_threshold(con: duckdb.DuckDBPyConnection) -> Decimal:
    """The query threshold in rupees (the rule "query_threshold"): a difference at or above it
    needs a query."""
    return cast(Decimal, read(con, "query_threshold").value)


def days(con: duckdb.DuckDBPyConnection, name: str) -> int:
    """A rule given in whole days (credit terms, a matching window)."""
    return cast(int, read(con, name).value)


def note(found: Resolved) -> str:
    """A rule as every output that used it names it: 'day_count = 365 (fin's default)'."""
    return f"{found.rule} = {found.shown} ({found.source})"

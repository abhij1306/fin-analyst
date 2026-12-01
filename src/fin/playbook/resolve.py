"""Which value a rule has for a company (SPEC-22 section 0): the confirmed entry of the engagement
whose rules are in force, else a confirmed entry for every company, else fin's default; with where
the value came from, which every output that used the rule names.

The engagement whose rules are in force is the company's latest, open or closed: the one its views,
reports and databook read. Closing an engagement keeps its rules, so nothing it reported changes;
the next engagement opened brings its own (reading in docs/decisions/SPEC-22.md)."""

from dataclasses import dataclass
from pathlib import Path

import duckdb

from fin.db.conn import connect
from fin.diligence.engagement import open_engagement_row
from fin.paths import company_db_path
from fin.playbook.rules import RULES, Value, format_value, known_rule, parse_value
from fin.playbook.store import Entry, load

DEFAULT = "fin's default"


@dataclass(frozen=True)
class Resolved:
    rule: str
    value: Value
    entry: str | None
    source: str

    @property
    def shown(self) -> str:
        return format_value(self.value)


def open_engagement_id(root: Path, company: str | None) -> int | None:
    """The company's open engagement, or None (no company, no database, none open)."""
    if company is None:
        return None
    path = company_db_path(root, company)
    if not path.is_file():
        return None
    with connect(path) as con:
        row = open_engagement_row(con)
    return None if row is None else int(row["engagement_id"])


def engagement_in_force(con: duckdb.DuckDBPyConnection) -> int | None:
    """The latest engagement of the open company database, open or closed, or None."""
    row = con.execute("SELECT max(engagement_id) FROM engagement").fetchone()
    return None if row is None or row[0] is None else int(row[0])


def in_force_id(root: Path, company: str | None) -> int | None:
    """The engagement whose rules are in force for the company, or None (no company, no database,
    no engagement)."""
    if company is None:
        return None
    path = company_db_path(root, company)
    if not path.is_file():
        return None
    with connect(path) as con:
        return engagement_in_force(con)


def in_force(
    entries: tuple[Entry, ...], company: str | None, engagement: int | None
) -> list[Entry]:
    """The confirmed entries for every company, and those of `engagement` (the one in force)."""
    return [
        e
        for e in entries
        if e.status == "confirmed"
        and (e.scope == "all" or (e.scope == company and e.engagement == engagement))
    ]


def source_of(entry: Entry | None) -> str:
    return DEFAULT if entry is None else f"playbook {entry.id}, the user's words, {entry.date}"


def resolve(
    entries: tuple[Entry, ...], name: str, company: str | None, engagement: int | None
) -> Resolved:
    """The rule's value from these entries: the engagement's entry over an `all` one over the
    default. A withdrawn, rejected or proposed entry is never used."""
    rule = known_rule(name)
    setting = [e for e in in_force(entries, company, engagement) if e.rule == name]
    chosen = next((e for e in setting if e.scope != "all"), None) or next(iter(setting), None)
    if chosen is None or chosen.value is None:
        return Resolved(name, rule.default, None, DEFAULT)
    return Resolved(name, parse_value(name, chosen.value), chosen.id, source_of(chosen))


def rule(root: Path, company: str | None, name: str) -> Resolved:
    """The value of rule `name` for the company (None: for every company), read once per command.
    E710 for an unknown rule; E712 when playbook.toml cannot be read."""
    known_rule(name)
    entries = load(root).entries
    return resolve(entries, name, company, in_force_id(root, company))


def every_rule(root: Path, company: str | None) -> list[Resolved]:
    entries = load(root).entries
    engagement = in_force_id(root, company)
    return [resolve(entries, name, company, engagement) for name in RULES]


def waiting(entry: Entry, company: str, open_id: int | None) -> bool:
    """A proposed entry the user can still confirm for the company: one for every company, or one
    of its open engagement (a closed engagement's proposal can only be rejected)."""
    if entry.status != "proposed":
        return False
    return entry.scope == "all" or (entry.scope == company and entry.engagement == open_id)


def proposed_count(root: Path, company: str) -> int:
    """Proposed entries waiting for the user (`waiting`)."""
    open_id = open_engagement_id(root, company)
    return sum(waiting(e, company, open_id) for e in load(root).entries)

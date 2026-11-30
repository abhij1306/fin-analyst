"""Which value a rule has for a company (SPEC-22 section 0): the open engagement's confirmed entry,
else a confirmed entry for every company, else fin's default; with where the value came from, which
every output that used the rule names."""

from dataclasses import dataclass
from pathlib import Path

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


def in_force(
    entries: tuple[Entry, ...], company: str | None, engagement: int | None
) -> list[Entry]:
    """The confirmed entries for every company, and the open engagement's."""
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
    return resolve(entries, name, company, open_engagement_id(root, company))


def every_rule(root: Path, company: str | None) -> list[Resolved]:
    entries = load(root).entries
    engagement = open_engagement_id(root, company)
    return [resolve(entries, name, company, engagement) for name in RULES]

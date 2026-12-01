"""The playbook file, `playbook.toml` in the data folder (SPEC-22 section 0): reading and checking
it (E712 names the line), writing it in one step after a backup, the `playbook_changes` audit row,
and whether it was edited outside fin (its hash is not the one fin last recorded)."""

import hashlib
import json
import re
import tomllib
from dataclasses import MISSING, asdict, dataclass, fields
from datetime import date
from pathlib import Path
from typing import Any

from fin.actor import is_ai
from fin.audit.errors import FinError, PlaybookUnreadable
from fin.audit.logger import Run
from fin.db.conn import connect
from fin.paths import COMPANY_NAME, atomic_write, audit_db_path, playbook_path
from fin.playbook.rules import parse_value
from fin.query.write import backup

TOPICS = (
    "sources",
    "revenue",
    "customers",
    "margins",
    "adjustments",
    "queries",
    "reconciliation",
    "mapping",
    "reporting",
    "other",
)
STATUSES = ("confirmed", "proposed", "withdrawn", "rejected")
ENTRY_ID = re.compile(r"P-\d{3,9}", re.ASCII)
DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
DELETE = "\x7f"
DELETE_ESCAPED = chr(92) + "u007f"
HEADER = (
    "# The user's standing decisions (fin playbook). Change them with `fin playbook` or on the\n"
    "# Playbook screen: each change is backed up and logged. A hand edit is read, and shown as\n"
    "# edited outside fin until the next change through fin; an entry confirmed by hand stays\n"
    "# marked until it is withdrawn through fin.\n"
)


@dataclass(frozen=True)
class Entry:
    id: str
    decision: str
    words: str
    date: str
    scope: str
    topic: str
    status: str
    source: str
    actor: str
    on_request: bool
    run_id: str
    engagement: int | None = None
    rule: str | None = None
    value: str | None = None
    replaces: str | None = None
    document: str | None = None
    decided_by: str | None = None
    decided_run: str | None = None
    withdrawn_words: str | None = None

    @property
    def number(self) -> int:
        return int(self.id[2:])


FIELDS = {f.name: f for f in fields(Entry)}
REQUIRED = [name for name, f in FIELDS.items() if f.default is MISSING]


@dataclass(frozen=True)
class Playbook:
    """The entries as read, the file's hash (None: no file yet) and whether it was edited outside
    fin."""

    entries: tuple[Entry, ...]
    sha256: str | None
    edited_outside: bool

    def get(self, entry_id: str) -> Entry | None:
        return next((e for e in self.entries if e.id == entry_id), None)

    def next_id(self, offset: int = 0) -> str:
        return f"P-{max((e.number for e in self.entries), default=0) + 1 + offset:03d}"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _line(text: str, index: int) -> int:
    """The line of the `index`-th [[entry]] table (1-based), or 1 when it cannot be found."""
    starts = [n for n, line in enumerate(text.splitlines(), 1) if line.strip() == "[[entry]]"]
    return starts[index] if index < len(starts) else 1


def _key_line(text: str, key: str) -> int:
    """The line where the top-level `key` starts (1-based), or 1 when it cannot be found."""
    start = re.compile(rf"\[*\s*[\"']?{re.escape(key)}\b")
    found = (n for n, line in enumerate(text.splitlines(), 1) if start.match(line.strip()))
    return next(found, 1)


def _field_problem(name: str, value: Any) -> str | None:
    if name == "on_request":
        return None if isinstance(value, bool) else "must be true or false"
    if name == "engagement":
        ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
        return None if ok else "must be a whole number above 0"
    ok = isinstance(value, str) and bool(value.strip())
    return None if ok else "must be text that is not empty"


def _problems(raw: dict[str, Any]) -> list[str]:
    unknown = sorted(set(raw) - set(FIELDS))
    missing = [name for name in REQUIRED if name not in raw]
    found = [f"unknown field {name!r}" for name in unknown]
    found += [f"missing field {name!r}" for name in missing]
    for name in sorted(set(raw) & set(FIELDS)):
        problem = _field_problem(name, raw[name])
        if problem:
            found.append(f"{name} {problem}")
    return found


def is_day(text: str) -> bool:
    if not DAY.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _rule_problems(entry: Entry) -> list[str]:
    if (entry.rule is None) != (entry.value is None):
        return ["rule and value go together"]
    if entry.rule is None or entry.value is None:
        return []
    try:
        parse_value(entry.rule, entry.value)
    except FinError as error:
        return [error.message]
    return []


def _meaning(entry: Entry) -> list[str]:
    found = []
    if not ENTRY_ID.fullmatch(entry.id):
        found.append(f"id {entry.id!r} is not P-001 style")
    if entry.status not in STATUSES:
        found.append(f"status {entry.status!r} is not one of {', '.join(STATUSES)}")
    if entry.topic not in TOPICS:
        found.append(f"topic {entry.topic!r} is not one of {', '.join(TOPICS)}")
    if not is_day(entry.date):
        found.append(f"date {entry.date!r} is not YYYY-MM-DD")
    company = entry.scope != "all"
    if company and not COMPANY_NAME.match(entry.scope):
        found.append(f"scope {entry.scope!r} is not all or a company")
    if company != (entry.engagement is not None):
        found.append("a company scope needs its engagement, and scope all none")
    return found + _rule_problems(entry)


def setting_same_rule(entries: list[Entry], entry: Entry, allowed: str | None = None) -> str | None:
    """A confirmed entry other than `entry` and `allowed` that sets the same rule for the same
    scope, or None."""
    if entry.rule is None:
        return None
    return next(
        (
            e.id
            for e in entries
            if e.status == "confirmed"
            and e.id not in (entry.id, allowed)
            and e.rule == entry.rule
            and (e.scope, e.engagement) == (entry.scope, entry.engagement)
        ),
        None,
    )


def _entry(raw: object, earlier: list[Entry]) -> tuple[Entry | None, list[str]]:
    if not isinstance(raw, dict):
        return None, ["not a table"]
    problems = _problems(raw)
    if problems:
        return None, problems
    entry = Entry(**raw)
    problems = _meaning(entry)
    if any(entry.id == e.id for e in earlier):
        problems.append(f"id {entry.id} is used twice")
    twin = entry.status == "confirmed" and setting_same_rule(earlier, entry)
    if twin:
        problems.append(f"{twin} already sets {entry.rule} for this scope: keep one")
    return entry, problems


def parse(text: str, where: str) -> tuple[Entry, ...]:
    """The entries of a playbook text. E712 naming the line for anything that is not valid."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PlaybookUnreadable(f"{where} cannot be read: {exc}").with_context(file=where) from exc
    tables = data.pop("entry", [])
    if data or not isinstance(tables, list):
        key = min(data) if data else "entry"
        line = _key_line(text, key)
        raise PlaybookUnreadable(
            f"{where} line {line}: holds something other than [[entry]] tables: {key}"
        ).with_context(file=where, line=line)
    entries: list[Entry] = []
    for index, raw in enumerate(tables):
        entry, problems = _entry(raw, entries)
        if problems or entry is None:
            line = _line(text, index)
            raise PlaybookUnreadable(
                f"{where} line {line}: entry {index + 1}: {'; '.join(problems)}"
            ).with_context(file=where, line=line)
        entries.append(entry)
    return tuple(entries)


def last_recorded(root: Path) -> str | None:
    """The hash of playbook.toml fin wrote last (`playbook_changes`), or None."""
    path = audit_db_path(root)
    if not path.is_file():
        return None
    with connect(path) as con:
        row = con.execute(
            "SELECT sha256 FROM playbook_changes ORDER BY recorded_at DESC LIMIT 1"
        ).fetchone()
    return None if row is None else row[0]


def _read(path: Path) -> tuple[bytes, str]:
    try:
        data = path.read_bytes()
        return data, data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PlaybookUnreadable(f"{path.name} cannot be read: {exc}").with_context(
            file=path.name
        ) from exc


def read_entries(root: Path) -> tuple[Entry, ...]:
    """The entries only (none without a file), without asking the audit database whether fin wrote
    the file last: what a database open reads (`fin.playbook.values`). E712 when unreadable."""
    path = playbook_path(root)
    return parse(_read(path)[1], path.name) if path.is_file() else ()


def load(root: Path) -> Playbook:
    """The playbook. An empty one when the file does not exist; edited outside fin when fin wrote
    one before (it was deleted by hand). E712 when it cannot be read."""
    path = playbook_path(root)
    if not path.is_file():
        return Playbook((), None, last_recorded(root) is not None)
    data, text = _read(path)
    sha = _sha(data)
    return Playbook(parse(text, path.name), sha, sha != last_recorded(root))


def changed_outside(root: Path, entries: tuple[Entry, ...]) -> list[str]:
    """The confirmed entries that are not as fin last recorded them in `playbook_changes`: added
    or changed by a hand edit, so no row records the user's decision. Unlike `edited_outside`,
    this stays until fin records a change of the entry (`fin playbook withdraw`)."""
    path = audit_db_path(root)
    recorded: dict[str, Any] = {}
    if path.is_file():
        with connect(path) as con:
            rows = con.execute(
                "SELECT entry_id, entry FROM playbook_changes ORDER BY recorded_at"
            ).fetchall()
        recorded = {entry_id: json.loads(text) for entry_id, text in rows}
    return [e.id for e in entries if e.status == "confirmed" and recorded.get(e.id) != asdict(e)]


def _toml(value: str | int | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(value, ensure_ascii=False).replace(DELETE, DELETE_ESCAPED)


def dump(entries: list[Entry]) -> str:
    """The playbook text: the header, then one [[entry]] table per entry, fields in order."""
    parts = [HEADER]
    for entry in entries:
        values = asdict(entry).items()
        lines = [f"{name} = {_toml(value)}" for name, value in values if value is not None]
        parts.append("\n[[entry]]\n" + "\n".join(lines) + "\n")
    return "".join(parts)


@dataclass(frozen=True)
class Saved:
    sha256: str
    backup_path: str | None


def save(run: Run, entries: list[Entry], before: Playbook) -> Saved:
    """Write the entries to playbook.toml in one step, after backing up the file as it was. E712
    when the file changed since `before` was read, or the text would not read back the same."""
    path = playbook_path(run.root)
    current = _sha(path.read_bytes()) if path.is_file() else None
    if current != before.sha256:
        raise PlaybookUnreadable(
            f"{path.name} changed while this run was changing it; nothing written: run it again"
        )
    text = dump(entries)
    if list(parse(text, path.name)) != entries:
        raise PlaybookUnreadable(f"{path.name}: the entries would not read back as written")
    copy = backup(run.root, path, run) if path.is_file() else None
    atomic_write(path, text)
    where = None if copy is None else copy.relative_to(run.root).as_posix()
    return Saved(_sha(text.encode("utf-8")), where)


def record(run: Run, entry: Entry, action: str, actor: str, saved: Saved) -> None:
    """Append the change to the audit table `playbook_changes`, with the entry as JSON. An AI
    that changes the playbook does it because the user asked, except a proposal."""
    run.record(
        "playbook_changes",
        {
            "entry_id": entry.id,
            "action": action,
            "actor": actor,
            "on_request": action != "proposed" and is_ai(actor),
            "entry": json.dumps(asdict(entry), ensure_ascii=False),
            "sha256": saved.sha256,
            "backup_path": saved.backup_path,
        },
    )

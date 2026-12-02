"""Changes to the playbook (SPEC-22 section 0): an entry the user decided (`add`, only with the
user's words), entries Claude proposes from the user's own document (`propose`), the user's confirm
or reject, and a withdrawal. Each change is checked in full first (E710, E711, E713), then
playbook.toml is backed up and rewritten in one step and each changed entry gets its change row. The
moves are those of every stored item (`fin.proposals`): a proposed entry is confirmed or rejected, a
confirmed one withdrawn."""

import json
import re
import shutil
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

from fin.actor import CLAUDE, is_ai
from fin.audit.errors import (
    DataFolderNotWritable,
    PlaybookChangeRefused,
    PlaybookEntryInvalid,
    PlaybookProposalsInvalid,
)
from fin.audit.logger import Run
from fin.paths import COMPANY_NAME, playbook_sources_dir
from fin.playbook.resolve import open_engagement_id
from fin.playbook.rules import format_value, parse_value
from fin.playbook.store import (
    TOPICS,
    Entry,
    Playbook,
    is_day,
    load,
    record,
    save,
    setting_same_rule,
)
from fin.proposals import decision
from fin.status import companies

ID_TEXT = re.compile(r"(?:[Pp]-?)?(\d{1,9})", re.ASCII)
LIVE = ("confirmed", "proposed")
PROPOSAL_KEYS = {"decision", "words", "topic", "section", "scope", "rule", "value", "date"}
MAX_PROPOSALS = 500


@dataclass(frozen=True)
class NewEntry:
    """What the user decided, as given: `scope` is "all" or a company."""

    decision: str
    words: str
    topic: str
    scope: str
    rule: str | None = None
    value: str | None = None
    date: str | None = None
    source: str | None = None
    replaces: str | None = None


def entry_id(text: str) -> str:
    """`P-004` from "P-004", "p-4" or "4". E711 for anything else."""
    match = ID_TEXT.fullmatch(text.strip())
    if match is None:
        raise PlaybookChangeRefused(f"{text[:20]!r} is not a playbook entry id such as P-001")
    return f"P-{int(match[1]):03d}"


def _text(name: str, value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        raise PlaybookEntryInvalid(
            f"give the {name}; an entry needs the user's decision in their words"
        )
    return text


def _scope(root: Path, scope: str) -> tuple[str, int | None]:
    """("all", None), or the company and its open engagement. E710 otherwise."""
    if scope == "all":
        return scope, None
    if not COMPANY_NAME.match(scope) or scope not in companies(root):
        raise PlaybookEntryInvalid(
            f"unknown scope {scope[:40]!r}; use all or a company fin has"
        ).with_context(scope=scope)
    engagement = open_engagement_id(root, scope)
    if engagement is None:
        raise PlaybookEntryInvalid(
            f"{scope} has no open engagement: an entry for one company belongs to its open "
            "engagement; open one (`fin engagement open`) or use scope all"
        ).with_context(scope=scope)
    return scope, engagement


def _rule(rule: str | None, value: str | None) -> tuple[str | None, str | None]:
    rule = (rule or "").strip() or None
    value = (value or "").strip() or None
    if rule is None:
        if value is not None:
            raise PlaybookEntryInvalid("a value needs the rule it sets (--rule)")
        return None, None
    if value is None:
        raise PlaybookEntryInvalid(f"give the value of {rule} (--value)")
    return rule, format_value(parse_value(rule, value))


def _day(text: str | None) -> str:
    if text is None or not text.strip():
        return date.today().isoformat()
    if not is_day(text.strip()):
        raise PlaybookEntryInvalid(f"date {text[:20]!r} is not YYYY-MM-DD").with_context(date=text)
    return text.strip()


def _topic(topic: str) -> str:
    if topic not in TOPICS:
        raise PlaybookEntryInvalid(
            f"unknown topic {topic[:40]!r}; use one of {', '.join(TOPICS)}"
        ).with_context(topic=topic)
    return topic


def _draft(root: Path, new: NewEntry, entry: str, run: Run, actor: str) -> Entry:
    """The checked entry (status confirmed: the caller changes it for a proposal). An entry that
    sets a rule needs no decision or topic of its own: they default to "rule = value" and other."""
    rule, value = _rule(new.rule, new.value)
    decision = (new.decision or "").strip() or (f"{rule} = {value}" if rule else "")
    decision, words = _text("decision", decision), _text("words", new.words)
    scope, engagement = _scope(root, new.scope.strip())
    day = _day(new.date)
    return Entry(
        id=entry,
        decision=decision,
        words=words,
        date=day,
        scope=scope,
        topic=_topic((new.topic or "").strip() or ("other" if rule else "")),
        status="confirmed",
        source=(new.source or "").strip() or f"chat {day}",
        actor=actor,
        on_request=is_ai(actor),
        run_id=run.run_id,
        engagement=engagement,
        rule=rule,
        value=value,
    )


def _replaced(book: Playbook, replaces: str | None) -> Entry | None:
    if replaces is None or not replaces.strip():
        return None
    try:
        old = book.get(entry_id(replaces))
    except PlaybookChangeRefused as error:
        raise PlaybookEntryInvalid(error.message) from error
    if old is None or old.status not in LIVE:
        why = "is not an entry" if old is None else f"is {old.status}"
        raise PlaybookEntryInvalid(f"--replaces {replaces.strip()} {why}; nothing changed")
    return old


def _write(run: Run, book: Playbook, changed: list[tuple[Entry, str]], actor: str) -> list[Entry]:
    """Save the playbook with the changed entries (new ones appended) and record each change."""
    by_id = {e.id: e for e, _ in changed}
    entries = [by_id.pop(e.id, e) for e in book.entries] + list(by_id.values())
    saved = save(run, entries, book)
    for entry, action in changed:
        record(run, entry, action, actor, saved)
    return [entry for entry, _ in changed]


def add(run: Run, new: NewEntry, *, actor: str) -> list[Entry]:
    """Record a decision the user made, in their words (confirmed). An entry it replaces becomes
    withdrawn in the same run. E710 when anything is refused."""
    book = load(run.root)
    entry = _draft(run.root, new, book.next_id(), run, actor)
    old = _replaced(book, new.replaces)
    entry = replace(entry, replaces=old and old.id)
    clash = setting_same_rule(list(book.entries), entry, old.id if old else None)
    if clash:
        raise PlaybookEntryInvalid(
            f"{clash} already sets {entry.rule} for this scope; give --replaces {clash} to replace "
            "it, or withdraw it first"
        ).with_context(entry=clash)
    changed = [(entry, "added")]
    if old is not None:
        gone = _moved(old, "withdrawn" if old.status == "confirmed" else "rejected", run, actor)
        changed.append((gone, gone.status))
    return _write(run, book, changed, actor)


def _proposal(raw: object) -> tuple[NewEntry, str]:
    if not isinstance(raw, dict):
        raise PlaybookEntryInvalid("not an object with decision, words, topic and section")
    unknown = sorted(set(raw) - PROPOSAL_KEYS)
    if unknown or not all(isinstance(v, str) for v in raw.values()):
        raise PlaybookEntryInvalid(
            f"fields must be text, and only {', '.join(sorted(PROPOSAL_KEYS))} (found {unknown})"
        )
    fields: dict[str, Any] = {k: raw.get(k) for k in ("decision", "words", "rule", "value", "date")}
    new = NewEntry(topic=raw.get("topic", ""), scope=raw.get("scope", "all"), **fields)
    return new, _text("section", raw.get("section"))


def _proposals(path: Path) -> list[Any]:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PlaybookProposalsInvalid(f"{path.name} cannot be read as JSON: {exc}") from exc
    if not isinstance(items, list) or not 0 < len(items) <= MAX_PROPOSALS:
        raise PlaybookProposalsInvalid(
            f"{path.name} must be a JSON list of 1 to {MAX_PROPOSALS} entries; nothing stored"
        )
    return items


def _archive(run: Run, document: Path) -> str:
    folder = playbook_sources_dir(run.root)
    target = folder / f"{run.run_id}-{document.name}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(document, target)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot keep {document.name} in {folder}: {exc}") from exc
    return target.relative_to(run.root).as_posix()


def propose(run: Run, proposals: Path, document: Path) -> list[Entry]:
    """Store Claude's entries drawn from the user's own document as proposed, each with its
    section or page and the passage as its words; the document is kept under playbook/sources/.
    E713 naming the entry refused; nothing is stored then."""
    if not document.is_file():
        raise PlaybookProposalsInvalid(f"no document {document}; nothing stored")
    book = load(run.root)
    drafts = []
    for index, raw in enumerate(_proposals(proposals)):
        try:
            new, section = _proposal(raw)
            entry = _draft(run.root, new, book.next_id(index), run, CLAUDE)
        except PlaybookEntryInvalid as error:
            raise PlaybookProposalsInvalid(
                f"entry {index + 1} of {proposals.name}: {error.message}; nothing stored"
            ).with_context(entry=index + 1) from error
        drafts.append(replace(entry, source=f"{document.name}, {section}", on_request=False))
    kept = _archive(run, document)
    changed = [(replace(e, status="proposed", document=kept), "proposed") for e in drafts]
    return _write(run, book, changed, CLAUDE)


def _found(book: Playbook, ids: list[str]) -> list[Entry]:
    found = []
    for text in dict.fromkeys(ids):
        entry = book.get(entry_id(text))
        if entry is None:
            raise PlaybookChangeRefused(f"no playbook entry {text.strip()}; nothing changed")
        found.append(entry)
    return found


def _moved(entry: Entry, target: str, run: Run, actor: str, **more: str) -> Entry:
    """`entry` moved to `target` (`fin.proposals.decision`). E711 for a move the lifecycle
    refuses."""
    try:
        done = decision({"status": entry.status}, entry.id, target, actor, run.run_id,
                        what="entry", refused=PlaybookChangeRefused)  # fmt: skip
    except PlaybookChangeRefused as error:
        raise PlaybookChangeRefused(f"{error.message}; nothing changed").with_context(
            entry=entry.id, status=entry.status
        ) from error
    return replace(entry, status=target, decided_by=done["actor"], decided_run=run.run_id, **more)


def _still_open(root: Path, entry: Entry) -> None:
    """E711 when a company entry's engagement is no longer open: confirming it would change what a
    closed engagement reported."""
    if entry.scope == "all" or entry.engagement == open_engagement_id(root, entry.scope):
        return
    raise PlaybookChangeRefused(
        f"{entry.id} was proposed for engagement #{entry.engagement} of {entry.scope}, which is "
        "not open: reject it (fin playbook reject), and record the user's decision for the open "
        "engagement with fin playbook add; nothing changed"
    ).with_context(entry=entry.id, engagement=entry.engagement)


def decide(run: Run, ids: list[str], target: str, *, actor: str) -> list[Entry]:
    """Confirm or reject proposed entries (`target` "confirmed" or "rejected") when the user says.
    E711 for an unknown id, an entry not proposed, a company entry whose engagement is not open
    (confirm), or one whose rule a confirmed entry of the same scope sets."""
    book = load(run.root)
    entries = list(book.entries)
    changed = []
    for entry in _found(book, ids):
        done = _moved(entry, target, run, actor)
        if target == "confirmed":
            _still_open(run.root, entry)
        clash = setting_same_rule(entries, done) if target == "confirmed" else None
        if clash:
            raise PlaybookChangeRefused(
                f"{clash} already sets {done.rule} for this scope; withdraw it first; nothing "
                "changed"
            ).with_context(entry=done.id, clash=clash)
        entries = [done if e.id == done.id else e for e in entries]
        changed.append((done, target))
    return _write(run, book, changed, actor)


def withdraw_company(run: Run, company: str, *, actor: str) -> list[Entry]:
    """Set aside the live entries for one company when its data is deleted (`fin delete`): a
    confirmed one is withdrawn, a proposed one rejected (`fin.proposals`); they stay in the file, so
    a new company of the same name does not take them over."""
    book = load(run.root)
    words = f"fin delete {company}: the company's data was deleted"
    gone = [
        _moved(e, "withdrawn" if e.status == "confirmed" else "rejected", run, actor,
               withdrawn_words=words)
        for e in book.entries
        if e.scope == company and e.status in LIVE
    ]  # fmt: skip
    return _write(run, book, [(e, e.status) for e in gone], actor) if gone else []


def withdraw(run: Run, entry: str, words: str, *, actor: str) -> list[Entry]:
    """Withdraw a confirmed entry with the user's words; it stays in the file (a proposed one is
    rejected). E710 without the words, E711 for an unknown id or an entry not confirmed."""
    said = _text("words", words)
    book = load(run.root)
    [old] = _found(book, [entry])
    gone = _moved(old, "withdrawn", run, actor, withdrawn_words=said)
    return _write(run, book, [(gone, "withdrawn")], actor)

"""The decision playbook (SPEC-22 section 0) for the CLI (`fin playbook`) the playbook:
what is in force for a company, what is proposed, each rule's value and where it came from, and
fin's settings beside it; and the changes, each an audited run."""

from dataclasses import asdict
from pathlib import Path
from typing import Any

from fin.actor import decided_by
from fin.audit.errors import DependencyMissing, PlaybookChangeRefused, PlaybookEntryInvalid
from fin.audit.logger import Run
from fin.playbook import entries as changes
from fin.playbook import values
from fin.playbook.entries import NewEntry
from fin.playbook.resolve import in_force, in_force_id, open_engagement_id, resolve
from fin.playbook.rules import RULES
from fin.playbook.settings import Setting, named_in, settings
from fin.playbook.store import TOPICS, Entry, changed_outside, load
from fin.services.result import ActionResult, perform
from fin.status import companies

FILE = "playbook.toml"


def _entry(entry: Entry, found: list[Setting]) -> dict[str, Any]:
    return asdict(entry) | {
        "actor_label": decided_by(entry.actor, entry.on_request),
        "settings": named_in(entry, found),
    }


def _mine(entry: Entry, company: str | None) -> bool:
    return company is None or entry.scope in ("all", company)


def entry(root: Path, text: str) -> dict[str, Any]:
    """One entry of any status (`fin playbook show`). E711 for an unknown id, E712 when the file
    cannot be read."""
    found = load(root).get(changes.entry_id(text))
    if found is None:
        raise PlaybookChangeRefused(f"no playbook entry {text.strip()[:20]} (fin playbook list)")
    return asdict(found) | {"actor_label": decided_by(found.actor, found.on_request)}


def show(root: Path, company: str | None, topic: str | None = None) -> dict[str, Any]:
    """The playbook for the company (None: every company): entries in force (for every company
    and of the company's latest engagement, open or closed), proposed, and the others (withdrawn,
    rejected, or confirmed for another engagement), each with the settings its decision names; the
    confirmed entries with no record of the user's decision (a hand edit); each rule's value and
    source; fin's settings. E001 for an unknown company,
    E710 for an unknown topic, E712 when playbook.toml cannot be read."""
    if company is not None and company not in companies(root):
        raise DependencyMissing(f"no company {company!r}")
    if topic is not None and topic not in TOPICS:
        raise PlaybookEntryInvalid(f"unknown topic {topic[:40]!r}; use one of {', '.join(TOPICS)}")
    book = load(root)
    engagement = in_force_id(root, company)
    active = {e.id for e in in_force(book.entries, company, engagement)}
    unrecorded = set(changed_outside(root, book.entries))
    found, problem = settings(root, company)
    shown = [e for e in book.entries if _mine(e, company) and topic in (None, e.topic)]
    rules = [resolve(book.entries, name, company, engagement) for name in RULES]
    return {
        "file": FILE,
        "company": company,
        "engagement_id": engagement,
        "open_engagement_id": open_engagement_id(root, company),
        "edited_outside_fin": book.edited_outside,
        "confirmed_outside_fin": [e.id for e in shown if e.id in unrecorded],
        "topic": topic,
        "in_force": [_entry(e, found) for e in shown if e.id in active],
        "proposed": [_entry(e, found) for e in shown if e.status == "proposed"],
        "other": [_entry(e, found) for e in shown if e.id not in active and e.status != "proposed"],
        "rules": [
            {
                "rule": r.rule,
                "value": r.shown,
                "entry": r.entry,
                "source": r.source,
                "allowed": RULES[r.rule].allowed,
                "used_by": RULES[r.rule].used_by,
            }
            for r in rules
        ],
        "settings": [asdict(s) | {"words": list(s.words)} for s in found],
        "settings_problem": problem,
    }


def _scope_text(entry: dict[str, Any]) -> str:
    if entry["scope"] == "all":
        return "every company"
    return f"{entry['scope']}, engagement #{entry['engagement']}"


def format_entry(entry: dict[str, Any]) -> list[str]:
    head = f"{entry['id']} [{entry['topic']}] {_scope_text(entry)}: {entry['decision']}"
    if entry["status"] not in ("confirmed", "proposed"):
        head += f" ({entry['status']})"
    lines = [
        head,
        f'    the user\'s words: "{entry["words"]}" ({entry["date"]}; {entry["source"]})',
    ]
    if entry["rule"]:
        lines.append(f"    rule {entry['rule']} = {entry['value']}")
    if entry["withdrawn_words"]:
        lines.append(f'    withdrawn: "{entry["withdrawn_words"]}"')
    lines += [f"    setting {s['name']} is {s['value']} ({s['where']})" for s in entry["settings"]]
    return lines


def _section(title: str, rows: list[dict[str, Any]]) -> list[str]:
    lines = [f"{title}: {len(rows)}"]
    for row in rows:
        lines += ["  " + line for line in format_entry(row)]
    return lines


def format_show(data: dict[str, Any], *, full: bool = False) -> list[str]:
    """The playbook as text; rules at fin's default are only counted unless `full`."""
    who = data["company"] or "every company"
    head = f"playbook ({data['file']}) for {who}"
    if data["engagement_id"] is not None:
        head += f", engagement #{data['engagement_id']}"
    lines = [head]
    if data["edited_outside_fin"]:
        lines.append(
            "edited outside fin: the file is not as fin last wrote it; it is read as it is"
        )
    if data["confirmed_outside_fin"]:
        lines.append(
            f"confirmed outside fin, with no record of the user's decision: "
            f"{', '.join(data['confirmed_outside_fin'])}; withdraw it (fin playbook withdraw) and "
            "record the user's decision with fin playbook add"
        )
    lines += _section("in force", data["in_force"])
    lines += _section(
        "proposed, waiting for the user (fin playbook confirm|reject)", data["proposed"]
    )
    lines += _section("withdrawn, rejected or for another engagement", data["other"])
    decided = [r for r in data["rules"] if full or r["entry"]]
    if decided:
        lines.append("rules:")
        lines += [f"  {r['rule']} = {r['value']} ({r['source']})" for r in decided]
    if left := len(data["rules"]) - len(decided):
        lines.append(f"{left} rules at fin's default (`--full` lists them)")
    lines.append("fin's settings (changed where named):")
    if data["settings_problem"]:
        lines.append(f"  {data['settings_problem']}")
    lines += [f"  {s['name']} = {s['value']} ({s['where']})" for s in data["settings"]]
    return lines


def _lines(done: list[Entry], verb: str) -> list[str]:
    return [f"{e.id} {verb}: {e.decision}" for e in done]


def _synced(root: Path) -> list[str]:
    """Write the changed rule values into every company database (views read them there)."""
    changed = values.sync_all(root)
    return [f"rule values updated for {', '.join(changed)}"] if changed else []


def add_entry(root: Path, new: NewEntry, *, via: str, actor: str) -> ActionResult:
    """`fin playbook add`: a decision the user made, in their words."""

    def body(run: Run) -> list[str]:
        done = changes.add(run, new, actor=actor)
        return [
            f"{e.id} {'added' if e.status == 'confirmed' else e.status}: {e.decision}" for e in done
        ] + _synced(root)

    args = asdict(new) | {"via": via, "actor": actor}
    return perform(root, "playbook add", args, body)


def propose_entries(
    root: Path, proposals: Path, document: Path, *, via: str, actor: str
) -> ActionResult:
    """`fin playbook propose`: Claude's entries from the user's own document, as proposed."""

    def body(run: Run) -> list[str]:
        done = changes.propose(run, proposals, document)
        return [*_lines(done, "proposed"), "the user confirms or rejects each one"]

    args = {"proposals": str(proposals), "document": str(document), "via": via, "actor": actor}
    return perform(root, "playbook propose", args, body)


def decide_entries(
    root: Path, ids: list[str], target: str, *, via: str, actor: str
) -> ActionResult:
    """`fin playbook confirm|reject`: `target` is "confirmed" or "rejected"."""
    command = "playbook confirm" if target == "confirmed" else "playbook reject"

    def body(run: Run) -> list[str]:
        return _lines(changes.decide(run, ids, target, actor=actor), target) + _synced(root)

    return perform(root, command, {"ids": ids, "via": via, "actor": actor}, body)


def withdraw_entry(root: Path, entry: str, words: str, *, via: str, actor: str) -> ActionResult:
    """`fin playbook withdraw`: the entry stays in the file, withdrawn, with the user's words."""

    def body(run: Run) -> list[str]:
        return _lines(changes.withdraw(run, entry, words, actor=actor), "withdrawn") + _synced(root)

    args = {"id": entry, "words": words, "via": via, "actor": actor}
    return perform(root, "playbook withdraw", args, body)

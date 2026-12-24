"""What `fin ingest` says after a folder: counts, then only what the user or Claude has to do
something about, each reason with its next step once. Never the content of a file."""

import re
from dataclasses import dataclass
from typing import Any

from fin.diligence.bank_mask import hide_numbers
from fin.ingest import Outcome
from fin.intake.kinds import AS_TABLES, REASONS, has_kind, likely_kind
from fin.intake.load import TABLES, Load
from fin.intake.store import File, Loads
from fin.output.listed import few

SHOWN = 8
WIDTH = 220
LEFT_OUT = "columns not mapped (not stored)"
DATABOOK = "reference_databook"
ACTION = re.compile(r"`fin |not mapped|not confirmed|missing|^replaces |\bE\d{3}\b")
SAID_BELOW = re.compile(r"`fin (map|findings list) ")
STATES = ("loaded", "held", "already loaded", TABLES, "failed", "waiting for an engagement")
STATES += ("to load", "removed by you", "not loaded", "copy", "archive")


@dataclass(frozen=True)
class Report:
    """One run over a folder (`taken`: "in <folder>"): its files, where each content was loaded
    before (`before`), what this run loaded, and what waits for the user afterwards. `check`:
    nothing was loaded."""

    company: str
    taken: str
    files: list[File]
    before: Loads
    done: dict[str, Load]
    waiting: str = ""
    check: bool = False

    def states(self) -> list[tuple[File, str]]:
        """Each file with its state (STATES)."""
        seen: set[str] = set()
        return [(f, self._state(f, seen)) for f in self.files]

    def _state(self, f: File, seen: set[str]) -> str:
        if f.kind == "archive" and f.reason is None:
            return "archive"
        if f.sha256 is not None:
            if f.sha256 in seen:
                return "copy"
            seen.add(f.sha256)
        if f.location in self.done:
            state = self.done[f.location].outcome.state
            if state != "skipped":
                return state
        if f.sha256 in self.before.held:
            return "held"
        if f.sha256 in self.before.where:
            return "already loaded"
        if f.removed:
            return "removed by you"
        if f.reason is not None:
            stored = f.sha256 in self.before.tables or (self.check and f.reason in AS_TABLES)
            return TABLES if stored else "not loaded"
        if f.of_engagement and not self.before.engagement:
            return "waiting for an engagement"
        return "to load"


def _clip(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= WIDTH else flat[: WIDTH - 3] + "..."


def _by_kind(files: list[tuple[File, tuple[str, ...]]]) -> list[str]:
    """`trial_balance 3 (FY23, FY24, FY25)`, one line per kind."""
    kinds: dict[str, tuple[int, set[str]]] = {}
    for f, periods in files:
        count, spans = kinds.get(f.kind, (0, set()))
        kinds[f.kind] = (count + 1, spans | set(periods))
    return [
        f"  {kind} {count}" + (f" ({', '.join(sorted(spans))})" if spans else "")
        for kind, (count, spans) in kinds.items()
    ]


def format_report(r: Report) -> list[str]:
    """The summary as lines."""
    states = r.states()
    by: dict[str, list[File]] = {}
    for f, state in states:
        by.setdefault(state, []).append(f)
    counts = ", ".join(f"{len(by[s])} {s}" for s in STATES if s in by and s != "archive")
    total = len(states) - len(by.get("archive", []))
    out = [f"{r.company}: {total} files {r.taken}: {counts or 'nothing to load'}"]
    for state in ("loaded", "to load"):
        known = [
            (f, r.done[f.location].outcome.periods if f.location in r.done else ())
            for f in by.get(state, [])
            if f.kind != DATABOOK
        ]
        if known:
            out += [f"{state}:", *_by_kind(known)]
    out += _apart([f for s in ("loaded", "to load") for f in by.get(s, [])], r.company)
    out += _held(r, by.get("held", []))
    for f in by.get("failed", []):
        out += [f"failed: {f.name}: {_clip(_text(r, f))}", *_next(r.done[f.location].outcome)]
    if waits := by.get("waiting for an engagement"):
        out += [
            "need an open engagement: "
            + ", ".join(k.strip() for k in _by_kind([(f, ()) for f in waits])),
            f"  next: {_open(r.company)}, then this command again",
        ]
    out += _changed(r)
    out += _tables(r, by.get(TABLES, []))
    unread = by.get("not loaded", [])
    out += _not_loaded([f for f in unread if r.check or not f.told], r.company)
    if told := [f.name for f in unread if f.told and not r.check]:
        out.append(f"not loaded, as before: {few(told, SHOWN)} (--check says why)")
    if removed := by.get("removed by you"):
        out += [
            f"deleted from fin before, not loaded again: {few([f.name for f in removed], SHOWN)}",
            f"  next: to load one: fin ingest {r.company} <file>",
        ]
    out += _notes(r)
    if r.waiting:
        out.append(f"waiting for you: {r.waiting}")
    if r.check:
        out = [hide_numbers(line) for line in out] + ["nothing loaded (--check)"]
    return out


def _open(company: str) -> str:
    return (
        f"ask for the years and any part year, `fin engagement open {company} --periods "
        "FY24,FY25 [--stub FY26-H1]`"
    )


def _text(r: Report, f: File) -> str:
    return r.done[f.location].outcome.text.splitlines()[0]


def _next(outcome: Outcome) -> list[str]:
    return [f"  next: {_clip(outcome.next)}"] if outcome.next else []


def _apart(files: list[File], company: str) -> list[str]:
    books = [f.name for f in files if f.kind == DATABOOK]
    if not books:
        return []
    return [
        f"a third party's databook, kept apart from the company's figures: {few(books, SHOWN)}",
        f"  if it is the company's own: fin ingest {company} <file> --kind statements",
    ]


def _held(r: Report, files: list[File]) -> list[str]:
    if not files:
        return []
    lines = []
    for f in files:
        done = r.done[f.location].outcome if f.location in r.done else None
        found = r.before.where.get(str(f.sha256), f.kind)
        if done is not None and done.doc_id:
            found = f"doc_id {done.doc_id}, {done.findings} findings"
        lines.append(f"  {f.name}: {found}")
    return [
        "held, not in current figures until you accept or fix their findings:",
        *lines,
        f"  next: fin findings list {r.company}",
    ]


def _changed(r: Report) -> list[str]:
    """Statements that changed at the same path: both versions are loaded until the user says."""
    old = [
        (f.name, r.before.where[f.was])
        for f in r.files
        if f.was in r.before.where and r.before.where[f.was].startswith("doc_id")
    ]
    if not old:
        return []
    lines = [f"  {name}: its earlier version is {where}" for name, where in old]
    return [
        "changed since they were loaded:",
        *lines,
        f"  next: if the new file replaces it: fin document delete {r.company} <doc_id>",
    ]


def _tables(r: Report, files: list[File]) -> list[str]:
    """What is stored as plain tables, in one line, and the files among them that a column profile
    would load as their kind, by likely kind, with the one step that does it."""
    now = [f for f in files if f.location in r.done]
    others = [d for d in r.done.values() if d.tables and d.outcome.state != TABLES]
    out = []
    if r.done and (now or others):
        count = sum(r.done[f.location].tables for f in now) + sum(d.tables for d in others)
        rest = f" and the other sheets of {len(others)} loaded files" if others else ""
        out.append(
            f"stored as {count} plain tables for `fin sql`: {len(now)} files no kind reads{rest} "
            f"(`fin status {r.company} --full` lists them)"
        )
    waiting: dict[str, list[str]] = {}
    unsure = []
    for f in files:
        kind = likely_kind(f.name) if f.reason in ("no_layout", "statements_unreadable") else None
        if kind:
            waiting.setdefault(kind, []).append(f.name.rsplit("/", 1)[-1])
        elif f.reason in ("several_kinds", "statements_unreadable") and has_kind(f.name):
            unsure.append(f)
    if waiting:
        out.append("would load as their kind with a column profile (kind by the file's name):")
        out += [f"  {kind} {len(names)}: {few(names)}" for kind, names in waiting.items()]
        first = "" if r.before.engagement else f"{_open(r.company)}; then "
        out.append(f"  next: {first}{REASONS['no_layout'][1].replace('<company>', r.company)}")
    return out + _not_loaded(unsure, r.company)


def _not_loaded(files: list[File], company: str) -> list[str]:
    """Each reason once with its files and next step; a file stored as plain tables says so."""
    groups: dict[str, list[str]] = {}
    for f in files:
        groups.setdefault(str(f.reason), []).append(f.name)
    out = []
    for reason, names in groups.items():
        why, step = REASONS[reason]
        said = "only as plain tables" if reason in AS_TABLES else "not loaded"
        out += [f"{said}: {few(names, SHOWN)}: {why}",
                f"  next: {step.replace('<company>', company)}"]  # fmt: skip
    return out


def _notes(r: Report) -> list[str]:
    """The lines of the loads that ask for something, each once with the files it is about."""
    notes: dict[str, list[str]] = {}
    for f in r.files:
        done = r.done.get(f.location)
        if done is None or done.outcome.state == "failed":
            continue
        for text in (*done.lines, *done.outcome.text.splitlines()[1:]):
            if ACTION.search(text) and not SAID_BELOW.search(text):
                notes.setdefault(_clip(text), []).append(f.name)
    out = [f"note: {few(names, SHOWN)}: {text}" for text, names in notes.items()]
    if any(LEFT_OUT in text for text in notes):
        out.append(
            f"to keep such columns too, for `fin sql`: `fin ingest {r.company} <file> --kind table`"
        )
    return out


def as_data(r: Report) -> dict[str, Any]:
    """The JSON object of a folder: each file's name, state and what is known of it; a copy or a
    file loaded before with its state only."""
    files = []
    for f, state in r.states():
        name = hide_numbers(f.name) if r.check else f.name
        entry: dict[str, Any] = {"file": name, "state": state}
        if state not in ("copy", "archive", "already loaded"):
            entry |= {"kind": f.kind, "profile": f.profile, "period": f.period}
        if f.reason is not None:
            entry["reason"] = f.reason
        if (done := r.done.get(f.location)) is not None:
            o = done.outcome
            given = {"code": o.code, "doc_id": o.doc_id, "periods": list(o.periods),
                     "findings": o.findings, "next": o.next}  # fmt: skip
            entry |= {k: v for k, v in (given | {"tables": done.tables}).items() if v}
        files.append(entry)
    return {"company": r.company, "files": files, "waiting": r.waiting}

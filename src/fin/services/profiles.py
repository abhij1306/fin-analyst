"""Column profiles (SPEC-23 row 1) (`fin profile`): fin drafts one from the headers of a file no
profile reads (`fin.extract.draft`; or checks Claude's), shows what the file would load
as (`preview`, the load rolled back), and the user confirms or rejects it, and withdraws a
confirmed one (the lifecycle of `fin.proposals`). Each change is an audited run that backs up
the shared dictionary first and writes its change row.

A data-folder profile never takes a shipped profile's name (reading R1); a name is used once, so a
changed profile is a new proposal.
"""

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from itertools import count
from pathlib import Path
from typing import Any

from fin.actor import CLAUDE, decided_by
from fin.audit.errors import (
    EXIT_FAILURES,
    FinError,
    LayoutUnknown,
    ProfileDraftInvalid,
    ProfileUnknown,
    SourcePeriodInvalid,
)
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, transaction, utcnow
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.draft import drafts
from fin.extract.ledger import returns
from fin.extract.profile_store import rows
from fin.extract.profiles import (
    DATA_FOLDER,
    KINDS,
    NAME,
    SHIPPED,
    Profile,
    load_profile,
    norm,
    parse_profile,
    shipped_names,
)
from fin.extract.workbook import open_workbook
from fin.ids import chosen, parse, spelled
from fin.ingest_read import GivenUnit, sha256_of
from fin.intake import store
from fin.intake.kinds import likely_kind
from fin.paths import company_db_path, dictionary_db_path
from fin.proposals import FROM, VERB, backed_up, changed, decision, store_decision
from fin.services.result import ActionResult, perform

SAID = 6
NOT_READ = "sheets not read (no matching header): "
REPEATED = re.compile(
    r"^columns not mapped|^finding: |fin findings list|waiting for |^unit not confirmed|"
    r"^(?:trial balance|ledger vouchers|registers|fixed-asset register|payroll|GSTR-[123]B?) |"
    r"^(?:sales|purchase) sheet .*(?:no Total row to compare|Rs ([\d,.]+); its Total row: Rs \1$)|"
    r"by invoice date: \S+ Rs [\d,.]+$"
)
"""What a load says that its preview says already, or that the load itself says when it is made."""
WHOLE_YEAR = re.compile(r"FY\d\d")
ALIKE = {"name", "of", "the"}
WIDTH = 160
DRAFTED = ("no_layout", "statements_unreadable")
RANGE = re.compile(r"\d+-\d+")
SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)


def preview(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | Profile | None,
    given: GivenUnit | None = None,
    swap: bool = False,
    as_on: date | None = None,
) -> dict[str, Any]:
    """What `path` loads as with `profile` (a name, a draft, or None: the one that fits best):
    the load in a transaction that is rolled back (`fin.diligence.preview`). Writes nothing."""
    config = load_config(run.root)
    if kind == "bank":
        loaded = ingest_bank(run, config, company, path, profile, dry=True, swap=swap)
    else:
        loaded = ingest_source(
            run, config, company, path, kind, profile, given=given, as_on=as_on, dry=True, swap=swap
        )
    if loaded.preview is None:
        raise ProfileDraftInvalid(f"{path.name}: the load returned no preview")
    return loaded.preview


def draft(name: str, text: str, kind: str) -> Profile:
    """The draft as a profile. E106 when it cannot be one, or the name is taken."""
    if kind not in KINDS:
        raise ProfileDraftInvalid(f"kind {kind[:40]!r} is not one of {', '.join(KINDS)}")
    if NAME.fullmatch(name) is None:
        raise ProfileDraftInvalid(
            f"profile name {name[:60]!r}: use lower-case letters, digits and _ (at most 60)"
        )
    if name in shipped_names():
        raise ProfileDraftInvalid(
            f"{name!r} is a shipped profile's name; a data-folder profile takes a name of its own"
        )
    try:
        profile = parse_profile(name, text, DATA_FOLDER)
    except LayoutUnknown as exc:
        raise ProfileDraftInvalid(exc.message) from exc
    if profile.kind != kind:
        raise ProfileDraftInvalid(f"the draft reads {profile.kind}, not {kind} (its kind line)")
    return profile


def _read_draft(source: Path) -> str:
    try:
        return source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileDraftInvalid(f"cannot read the draft {source}: {exc}") from exc


def _store(run: Run, profile: Profile, company: str, path: Path, shown: dict[str, Any]) -> int:
    copy = backed_up(run, dictionary_db_path(run.root))
    with connect(dictionary_db_path(run.root), write=True) as con, transaction(con):
        if con.execute("SELECT 1 FROM column_profiles WHERE name = ?", [profile.name]).fetchone():
            raise ProfileDraftInvalid(
                f"profile name {profile.name!r} is already used; a changed profile is proposed "
                "under a new name"
            )
        found = con.execute(
            "INSERT INTO column_profiles (name, kind, text, sha256, origin, status, actor, "
            "on_request, company, file_name, preview, run_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'proposed', ?, false, ?, ?, ?, ?, ?) RETURNING profile_id",
            [profile.name, profile.kind, profile.text, profile.sha256, DATA_FOLDER, CLAUDE,
             company, path.name, json.dumps(shown, default=str), run.run_id, utcnow()],
        ).fetchone()  # fmt: skip
    if found is None:
        raise ProfileDraftInvalid(f"profile {profile.name!r} was not stored")
    detail = {"name": profile.name, "kind": profile.kind, "sha256": profile.sha256,
              "text": profile.text, "company": company, "file_name": path.name}  # fmt: skip
    changed(run, "profile", profile.name, "proposed", CLAUDE, detail, company=None,
            backup_path=copy)  # fmt: skip
    return int(found[0])


def _pairs(shown: dict[str, Any]) -> str:
    """`product = SKU; ...`, and how many headers are the field's own words."""
    told, alike = {}, set()
    for head in (h for h in shown["headers"] if h["field"]):
        name = head["field"].removeprefix("balance_")
        words = set(re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ",
                    head["header"]).casefold()))  # fmt: skip
        if words - ALIKE == set(name.split("_")):
            alike.add(name)
        else:
            told[f"{name} = {head['header']}"] = None
    named = [f"{len(alike)} more are headed by the field's own name"] if alike else []
    return "; ".join([*told, *named])


def format_preview(shown: dict[str, Any]) -> list[str]:
    """The preview in a few lines: the period, row count and totals, field = header, the headers
    left over, what the load says and the checks that do not tie, by count. Of a file with several
    loads (a sheet a year) the others are named with their totals."""
    lines = [f"{shown['file']}: {shown['kind']}, profile {shown['profile']}"]
    lines += [f"  {_covers(part)}" for part in (shown, *shown.get("more", []))]
    lines.append(f"  {_pairs(shown)}")
    if shown.get("other_sheets"):
        lines.append(f"  on its other sheets: {'; '.join(shown['other_sheets'])}")
    if shown["unmapped"]:
        lines.append(f"  not mapped: {', '.join(shown['unmapped'])}")
    if not _unstated(shown):
        lines.append(f"  unit: {shown['unit']} rupees per unit, from {shown['unit_from']}")
    said = [t for t in shown["lines"] if not REPEATED.search(t)]
    lines += [f"  {_short(line)}" for line in said[:SAID]]
    checks = Counter(f"{c['check_name']}: {c['finding']}" for c in shown["checks"])
    if checks:
        found = ", ".join(f"{name} ({count})" for name, count in checks.items())
        lines.append(f"  checks that do not tie: {found}")
    return lines


def _covers(shown: dict[str, Any]) -> str:
    """What one load of a preview covers: "FY25: lines 12"; its dates when it is no whole year."""
    figures = {
        k: "not stated" if v is None else f"{Decimal(v):,}"
        for k, v in shown.get("totals", {}).items()
    }
    totals = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in figures.items())
    whole = WHOLE_YEAR.fullmatch(shown["period"])
    dates = "" if whole else f" ({shown['first_date']} to {shown['last_date']})"
    return f"{shown['period']}{dates}: {totals}"


def _unstated(shown: dict[str, Any]) -> bool:
    """Whether the file states no unit and is read in rupees, or has none to state (a bank)."""
    in_rupees = Decimal(str(shown["unit"])) == 1
    return shown["kind"] == "bank" or (in_rupees and str(shown["unit_from"]).startswith("profile "))


def _short(text: str) -> str:
    return text if len(text) <= WIDTH else text[: WIDTH - 3] + "..."


def _texts(
    path: Path, kind: str | None, source: Path | None, name: str | None
) -> list[tuple[str, str, str]]:
    """(name, kind, text) of the drafts to propose: Claude's own (`source`), else those fin makes
    from the file's headers (`fin.extract.draft`), named after the file."""
    if source is not None:
        if kind is None:
            raise ProfileDraftInvalid("a draft of your own (--from) needs its --kind")
        return [(name or source.stem, kind, _read_draft(source))]
    stem = name or re.sub(r"[^a-z0-9]+", "_", path.stem.casefold()).strip("_")[:50] or "export"
    found = drafts(path, kind)
    ends = [f"_{parse_profile(stem, d.text).gst_return}" if len(found) > 1 else "" for d in found]
    return [(f"{stem}{end}", d.kind, d.text) for d, end in zip(found, ends, strict=True)]


def _free(root: Path, name: str) -> str:
    """`name`, or it with the first number no profile's name has."""
    used = {r["name"] for r in rows(root)} | set(shipped_names())
    names = (name if n == 1 else f"{name}_{n}" for n in count(1))
    return next(n for n in names if n not in used)


def _known(root: Path, text: str) -> str | None:
    """The profile that has this mapping already, proposed or confirmed."""
    same = [r for r in rows(root, origin=DATA_FOLDER)
            if r["text"] == text and r["status"] in ("proposed", "confirmed")]  # fmt: skip
    return f"{same[-1]['name']} (#{same[-1]['profile_id']}, {same[-1]['status']})" if same else None


def _other_sheets(profile: Profile, shown: dict[str, Any]) -> list[str]:
    """The headers the profile maps that are not on the first sheet shown."""
    columns = [c for c in (profile.columns, *profile.parts.values()) if c]
    seen = {norm(h["header"]) for h in shown["headers"]}
    return [f"{f} = {h}" for part in columns for h, f in part.items() if h not in seen]


@dataclass
class Drafting:
    """What one `fin profile propose` made: the lines of each preview, the ids to confirm, the
    files a profile maps already, those that need a date from the user, and each profile's name
    and preview as data (`--json`)."""

    lines: list[str] = field(default_factory=list)
    made: list[int] = field(default_factory=list)
    known: dict[str, list[str]] = field(default_factory=dict)
    undated: list[str] = field(default_factory=list)
    shown: list[dict[str, Any]] = field(default_factory=list)

    def said(self, company: str) -> list[str]:
        """Every line, then what is left to do, each once."""
        out = list(self.lines)
        out += [f"mapped already by {name}: {', '.join(files)}" for name, files in
                self.known.items()]  # fmt: skip
        if self.undated:
            out.append(
                f"no date in {', '.join(self.undated)}: ask the user the last day it covers, then "
                f"`fin profile propose {company} <file> --as-on YYYY-MM-DD` for each"
            )
        if self.made:
            if any(p["preview"]["kind"] != "bank" and _unstated(p["preview"]) for p in self.shown):
                out.append("a file with no unit above is read in rupees, for the user to confirm")
            ids = spelled(self.made).replace(",", "")
            out.append(
                f"nothing loaded. next: the user confirms them (`fin profile confirm {ids}`), "
                f"then `fin ingest {company}`"
            )
        return out


def _waiting(run: Run, company: str) -> list[Path]:
    """The files of the company's folders stored only as plain tables though their names are those
    of a kind a profile would load."""
    path = company_db_path(run.root, company)
    if not path.is_file():
        return []
    with connect(path) as con:
        known, loaded = store.remembered(con), store.loads(con).where
    return [
        Path(f.location)
        for f in known.values()
        if f.reason in DRAFTED and f.sha256 not in loaded and not f.removed and likely_kind(f.name)
    ]


def _unread(
    run: Run, company: str, path: Path, found: list[tuple[str, str, str]], as_on: date | None
) -> list[str]:
    """The sheets none of the drafts of a workbook of several returns reads. Reads the file with
    each before any is stored; one a profile maps already reads its own sheets."""
    left: list[set[str]] = []
    for called, kind, text in found:
        profile = draft(_free(run.root, called), text, kind)
        if _known(run.root, text):
            book = open_workbook(path, data_only=True)
            said = {s.title for p, on in returns(book, [profile]) for s, _ in on}
            left.append({s.title for s in book.worksheets} - said)
            continue
        lines = preview(run, company, path, kind, profile, as_on=as_on)["lines"]
        names = [t.removeprefix(NOT_READ) for t in lines if t.startswith(NOT_READ)]
        left.append({name for text in names for name in text.split(", ")})
    return sorted(set.intersection(*left))


def propose(
    root: Path,
    company: str,
    paths: list[Path],
    kind: str | None = None,
    source: Path | None = None,
    name: str | None = None,
    *,
    as_on: date | None = None,
    via: str,
    actor: str,
    kept: dict[str, Any] | None = None,
) -> ActionResult:
    """`fin profile propose`: draft a profile from each file's headers (or check Claude's draft,
    `source`), preview the file with it, store it proposed; one for each GST return a workbook
    holds. Without `paths`: every file `_waiting`. A file that cannot be drafted is said and the
    next one drafted. `kept` gets each profile's name and preview as data, for `--json`."""

    def one(
        run: Run, path: Path, called: str, its_kind: str, text: str, alone: bool, out: Drafting
    ) -> None:
        profile = draft(called if source else _free(run.root, called), text, its_kind)
        if rows(run.root, name=profile.name):
            raise ProfileDraftInvalid(
                f"profile name {profile.name!r} is already used; a changed profile is proposed "
                "under a new name"
            )
        shown = preview(run, company, path, its_kind, profile, as_on=as_on)
        if not alone:
            shown["lines"] = [t for t in shown["lines"] if not t.startswith(NOT_READ)]
        shown["other_sheets"] = _other_sheets(profile, shown)
        profile_id = _store(run, profile, company, path, shown)
        run.event("profile", f"proposed {profile.name} for {path.name}", context={"id": profile_id})
        head, *lines = format_preview(shown)
        out.lines += [f"#{profile_id} {head}", *lines]
        out.made.append(profile_id)
        out.shown.append({"profile": profile.name, "profile_id": profile_id, "preview": shown})

    def file(run: Run, path: Path, out: Drafting) -> None:
        found = _texts(path, kind, source, name)
        unread = _unread(run, company, path, found, as_on) if len(found) > 1 else []
        for called, its_kind, text in found:
            if source is None and (by := _known(run.root, text)):
                out.known.setdefault(by, []).append(path.name)
            else:
                one(run, path, called, its_kind, text, len(found) == 1, out)
        if unread:
            out.lines.append(f"{path.name}: sheets no profile above reads: {', '.join(unread)}")
        if as_on is not None:
            with connect(company_db_path(run.root, company), write=True) as con:
                store.keep_date(con, sha256_of(path), as_on, run.run_id)

    def body(run: Run) -> list[str]:
        out = Drafting()
        todo = paths or _waiting(run, company)
        for path in todo:
            try:
                file(run, path, out)
            except FinError as exc:
                if len(todo) == 1:
                    raise
                run.failed += 1
                run.failure_codes.append(exc.code)
                run.exit_code = EXIT_FAILURES
                run.log_error("profile", f"{path.name}: {exc.message}", exc.code, exc.context)
                if isinstance(exc, SourcePeriodInvalid) and "--as-on" in exc.message:
                    out.undated.append(path.name)
                else:
                    out.lines.append(f"{path.name}: not drafted: {exc}")
        if kept is not None:
            kept["proposed"] = out.shown
        return out.said(company) if todo else ["no file waits for a column profile"]

    args = {"company": company, "paths": [str(p) for p in paths], "kind": kind,
            "from": str(source or ""), "as_on": str(as_on or "")}  # fmt: skip
    return perform(root, "profile propose", args | {"name": name, "via": via, "actor": actor}, body)


def _proposed(root: Path, key: str) -> dict[str, Any]:
    """The data-folder profile named `key`, else with id `key`; "#5" is id 5 only. E107."""
    if key in shipped_names():
        raise ProfileUnknown(f"{key!r} is a shipped profile: fin's own, never decided")
    stored = rows(root, origin=DATA_FOLDER)
    found = [] if key.startswith("#") else [r for r in stored if r["name"] == key]
    found = found or [r for r in stored if f"#{r['profile_id']}" == "#" + key.removeprefix("#")]
    if not found:
        raise ProfileUnknown(
            f"no column profile {key.removeprefix('#')[:60]!r} in the data folder "
            "(fin profile list)"
        )
    return found[-1]


def _keyed(root: Path, keys: Sequence[str], target: str) -> list[str]:
    """The keys, a range of ids (`4-17`) as the profiles in it that wait for this."""
    out: list[str] = []
    for key in keys:
        if RANGE.fullmatch(key) is None:
            out.append(key)
            continue
        waiting = [r["profile_id"] for r in rows(root, status=FROM.get(target), origin=DATA_FOLDER)]
        out += [f"#{i}" for i in chosen(parse([key]), waiting, ProfileUnknown)]
    return list(dict.fromkeys(out))


def decide(root: Path, keys: Sequence[str], target: str, *, via: str, actor: str) -> ActionResult:
    """`fin profile confirm|reject|withdraw`: move data-folder profiles to `target`
    (`fin.proposals`), all or none. A withdrawn profile no longer reads a file; files it read stay
    loaded. E107 for an unknown profile or a move the lifecycle refuses."""
    command = f"profile {VERB.get(target, target)}"

    def body(run: Run) -> list[str]:
        named = [_proposed(run.root, key) for key in _keyed(run.root, keys, target)]
        found = list({row["profile_id"]: row for row in named}.values())
        moves = [
            (row, decision(row, row["name"], target, actor, run.run_id, what="profile",
                           refused=ProfileUnknown))
            for row in found
        ]  # fmt: skip
        for row, decided in moves:
            store_decision(run, dictionary_db_path(run.root), "column_profiles", "profile_id", row,
                           decided, store="profile", company=None)  # fmt: skip
            run.event("profile", f"{row['name']} {target}", context={"id": row["profile_id"]})
        _, last = moves[-1]
        who = decided_by(last["actor"], last["on_request"])
        ids = spelled([row["profile_id"] for row in found])
        called = f"profile {found[0]['name']}" if len(found) == 1 else f"profiles #{ids}"
        said = [f"{called} {target} by {who}"]
        gst = any(row["kind"] == "gst" for row in found)
        if target == "confirmed" and (company := found[0]["company"]):
            said.append(
                f"next: `fin ingest {company}` loads the files of its folders they read; one file: "
                f"`fin ingest {company} <file>`"
                + (" (`--kind gst --profile <name>` for one loaded already)" if gst else "")
            )
        return said

    return perform(root, command, {"profiles": list(keys), "via": via, "actor": actor}, body)


def _shipped(name: str) -> dict[str, Any]:
    profile = load_profile(name)
    return {
        "profile_id": None,
        "name": name,
        "kind": profile.kind,
        "origin": SHIPPED,
        "status": "confirmed",
        "actor": "fin",
        "sha256": profile.sha256,
        "text": profile.text,
    }


def _shown(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in row.items() if k != "preview"}
    out["actor_label"] = decided_by(row["actor"], row.get("on_request"))
    out["preview"] = json.loads(row["preview"]) if row.get("preview") else None
    return out


def list_profiles(
    root: Path, kind: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """The shipped profiles and the data folder's (proposed, confirmed, rejected), without their
    text or preview."""
    found = [_shipped(name) for name in shipped_names()]
    found += [_shown(r) for r in rows(root, origin=DATA_FOLDER)]
    keep = ("profile_id", "name", "kind", "origin", "status", "actor", "company", "file_name")
    return [
        {k: r.get(k) for k in keep} | {"created_at": r.get("created_at")}
        for r in found
        if kind in (None, r["kind"]) and status in (None, r["status"])
    ]


def proposed(root: Path) -> list[dict[str, Any]]:
    """The proposed profiles with their preview, oldest first."""
    return [_shown(r) for r in rows(root, status="proposed", origin=DATA_FOLDER)]


def show(root: Path, key: str) -> dict[str, Any]:
    """One profile with its text (and the preview fin showed when it was proposed); `key` is a
    name, an #id, or the sha256 a loaded file recorded (`profile_sha256`): the text that file was
    read with. E107."""
    if SHA256.fullmatch(key):
        return _by_sha256(root, key)
    if key in shipped_names():
        return _shipped(key)
    return _shown(_proposed(root, key))


def _by_sha256(root: Path, sha256: str) -> dict[str, Any]:
    """The stored profile text with this sha256 (a shipped one is stored when a file first loads
    with it, `fin.extract.profile_store.remember`). E107."""
    found = [r for r in rows(root) if r["sha256"] == sha256]
    if not found:
        raise ProfileUnknown(f"no column profile has sha256 {sha256[:12]}... (fin profile list)")
    return _shown(found[-1])


def format_list(found: list[dict[str, Any]], full: bool = True) -> list[str]:
    """One line each; without `full` fin's own are only counted."""
    own = [r for r in found if r["profile_id"] or full]
    lines = [
        f"{r['name']} [{r['kind']}] {r['origin']}, {r['status']}"
        + (f" (#{r['profile_id']}, for {r['file_name']})" if r["profile_id"] else "")
        for r in own
    ]
    if len(own) < len(found):
        lines.append(f"{len(found) - len(own)} of fin's own (`--full` lists them)")
    return lines or ["no column profiles"]


def format_show(data: dict[str, Any]) -> list[str]:
    """The profile's text and, of the preview, what the text does not say."""
    head = f"{data['name']} [{data['kind']}] {data['origin']}, {data['status']}"
    lines = [head, data["text"].rstrip()]
    if data.get("preview"):
        pairs = f"  {_pairs(data['preview'])}"
        lines += ["when proposed:", *(x for x in format_preview(data["preview"]) if x != pairs)]
    return lines

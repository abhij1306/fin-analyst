"""Column profiles (SPEC-23 row 1) (`fin profile`): fin drafts one from the headers of a file no
profile reads (`fin.extract.draft`; or checks a draft Claude wrote), shows what the file would load
as (`preview`, the load rolled back), and the user confirms or rejects it, and withdraws a
confirmed one (the lifecycle of `fin.proposals`). Each change is an audited run that backs up
`shared/dictionary.duckdb` first and writes its change row.

A data-folder profile never takes a shipped profile's name (reading R1); a name is used once, so a
changed profile is a new proposal under a new name and the old one stays.
"""

import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal
from itertools import count
from pathlib import Path
from typing import Any

from fin.actor import CLAUDE, decided_by
from fin.audit.errors import LayoutUnknown, ProfileDraftInvalid, ProfileUnknown
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, transaction, utcnow
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.draft import drafts
from fin.extract.profile_store import rows
from fin.extract.profiles import (
    DATA_FOLDER,
    KINDS,
    NAME,
    SHIPPED,
    Profile,
    as_argument,
    load_profile,
    norm,
    parse_profile,
    shipped_names,
)
from fin.ingest_read import GivenUnit
from fin.paths import dictionary_db_path
from fin.proposals import VERB, backed_up, changed, decision, store_decision
from fin.services.result import ActionResult, perform

SAID = 6
REPEATED = re.compile(
    r"^columns not mapped|^finding: |fin findings list|waiting for |"
    r"^(?:trial balance|ledger vouchers|registers|fixed-asset register|GSTR-[123]B?) "
)
WIDTH = 160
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


def format_preview(shown: dict[str, Any]) -> list[str]:
    """The preview in a few lines: field = header, the headers left over, the period and unit, the
    row count and totals, what the load says and the checks that do not tie, by count. Of a file
    with several loads (a sheet a year) the others are named with their totals."""
    pairs = [f"{h['field'].removeprefix('balance_')} = {h['header']}"
             for h in shown["headers"] if h["field"]]  # fmt: skip
    lines = [f"{shown['file']} read as {shown['kind']} with profile {shown['profile']}"]
    lines.append(f"  fields: {'; '.join(dict.fromkeys(pairs))}")
    if shown.get("other_sheets"):
        lines.append(f"  on its other sheets: {'; '.join(shown['other_sheets'])}")
    if shown["unmapped"]:
        lines.append(f"  not mapped: {', '.join(shown['unmapped'])}")
    lines += [f"  {_covers(part)}" for part in (shown, *shown.get("more", []))]
    lines.append(f"  unit: {_unit(shown)}")
    said = [t for t in shown["lines"] if not REPEATED.search(t)]
    lines += [f"  {_short(line)}" for line in said[:SAID]]
    checks = Counter(f"{c['check_name']}: {c['finding']}" for c in shown["checks"])
    found = ", ".join(f"{name} ({count})" for name, count in checks.items())
    lines.append(f"  checks that do not tie: {found or '0'}")
    return lines


def _covers(shown: dict[str, Any]) -> str:
    """What one load of a preview covers: "FY25 (2024-04-01 to 2025-03-31): lines 12"."""
    figures = {
        k: "not stated" if v is None else f"{Decimal(v):,}"
        for k, v in shown.get("totals", {}).items()
    }
    totals = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in figures.items())
    return f"{shown['period']} ({shown['first_date']} to {shown['last_date']}): {totals}"


def _unit(shown: dict[str, Any]) -> str:
    """The unit and where it came from; one only the profile gives is for the user to confirm."""
    unit, source = shown["unit"], shown["unit_from"]
    if shown["kind"] == "bank":
        return "the account's currency"
    if source.startswith("profile "):
        return f"{unit} rupees per unit: the file states none, so the user confirms it"
    return f"{unit} rupees per unit, from {source}"


def _short(text: str) -> str:
    return text if len(text) <= WIDTH else text[: WIDTH - 3] + "..."


def _texts(
    path: Path, kind: str | None, source: Path | None, name: str | None
) -> list[tuple[str, str, str]]:
    """(name, kind, text) of the drafts to propose: Claude's own (`source`), else those fin makes
    from the file's headers (`fin.extract.draft`), named after the file."""
    if kind is not None and kind not in KINDS:
        raise ProfileDraftInvalid(f"kind {kind[:40]!r} is not one of {', '.join(KINDS)}")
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
    """The line for a mapping that is already proposed or confirmed."""
    same = [r for r in rows(root, origin=DATA_FOLDER)
            if r["text"] == text and r["status"] in ("proposed", "confirmed")]  # fmt: skip
    return f"profile {same[-1]['name']} ({same[-1]['status']}) maps it" if same else None


def _other_sheets(profile: Profile, shown: dict[str, Any]) -> list[str]:
    """The headers the profile maps that are not on the first sheet shown."""
    columns = [c for c in (profile.columns, *profile.parts.values()) if c]
    seen = {norm(h["header"]) for h in shown["headers"]}
    return [f"{f} = {h}" for part in columns for h, f in part.items() if h not in seen]


def propose(
    root: Path,
    company: str,
    path: Path,
    kind: str | None = None,
    source: Path | None = None,
    name: str | None = None,
    *,
    as_on: date | None = None,
    via: str,
    actor: str,
    kept: dict[str, Any] | None = None,
) -> ActionResult:
    """`fin profile propose`: draft a profile from the file's headers (or check Claude's draft,
    `source`), preview the file with it, store it proposed; one for each GST return a workbook
    holds. `kept` gets each profile's name and preview as data, for `--json`."""

    def one(run: Run, called: str, its_kind: str, text: str, alone: bool) -> tuple[str, list[str]]:
        profile = draft(called if source else _free(run.root, called), text, its_kind)
        if rows(run.root, name=profile.name):
            raise ProfileDraftInvalid(
                f"profile name {profile.name!r} is already used; a changed profile is proposed "
                "under a new name"
            )
        shown = preview(run, company, path, its_kind, profile, as_on=as_on)
        if not alone:
            shown["lines"] = [t for t in shown["lines"] if not t.startswith("sheets not read")]
        shown["as_on"], shown["other_sheets"] = as_on, _other_sheets(profile, shown)
        profile_id = _store(run, profile, company, path, shown)
        if kept is not None:
            kept.setdefault("proposed", []).append(
                {"profile": profile.name, "profile_id": profile_id, "preview": shown}
            )
        run.event("profile", f"proposed {profile.name} for {path.name}", context={"id": profile_id})
        head, *lines = format_preview(shown)
        return profile.name, [f"{head} proposed as #{profile_id}, nothing loaded", *lines]

    def body(run: Run) -> list[str]:
        names, lines = [], []
        found = _texts(path, kind, source, name)
        for called, its_kind, text in found if len(found) > 1 else ():
            profile = draft(_free(run.root, called), text, its_kind)
            preview(run, company, path, its_kind, profile, as_on=as_on)
        for called, its_kind, text in found:
            if source is None and (said := _known(run.root, text)):
                lines.append(f"{path.name}: {said} already")
                continue
            made, said_of = one(run, called, its_kind, text, len(found) == 1)
            names.append(made)
            lines += said_of
        if names:
            lines.append(
                f"next: the user confirms it (fin profile confirm {' '.join(names)}), then the "
                "file is loaded"
            )
        return lines

    args = {"company": company, "path": str(path), "kind": kind, "from": str(source or ""),
            "as_on": str(as_on or "")}  # fmt: skip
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


def _dated(row: dict[str, Any]) -> str:
    """The --as-on the file was previewed with, for the command that loads it."""
    as_on = json.loads(row["preview"]).get("as_on") if row["preview"] else None
    return f" --as-on {as_on}" if as_on else ""


def decide(root: Path, key: str, target: str, *, via: str, actor: str) -> ActionResult:
    """`fin profile confirm|reject|withdraw`: move a data-folder profile to `target`
    (`fin.proposals`). A withdrawn profile no longer reads a file; files it read stay loaded.
    E107 for an unknown profile or a move the lifecycle refuses."""
    command = f"profile {VERB.get(target, target)}"

    def body(run: Run) -> list[str]:
        row = _proposed(run.root, key)
        decided = decision(row, row["name"], target, actor, run.run_id, what="profile",
                           refused=ProfileUnknown)  # fmt: skip
        store_decision(run, dictionary_db_path(run.root), "column_profiles", "profile_id", row,
                       decided, store="profile", company=None)  # fmt: skip
        run.event("profile", f"{row['name']} {target}", context={"id": row["profile_id"]})
        who = decided_by(decided["actor"], decided["on_request"])
        done = f"profile {row['name']} {target} by {who}"
        if target == "confirmed" and row["file_name"]:
            name, kind = as_argument(Path(row["file_name"])), row["kind"]
            return [
                f"{done}; load {name} again (fin ingest {row['company']} {name} --kind {kind} "
                f"--profile {row['name']}{_dated(row)})"
            ]
        return [done]

    return perform(root, command, {"profile": key, "via": via, "actor": actor}, body)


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


def format_list(found: list[dict[str, Any]]) -> list[str]:
    if not found:
        return ["no column profiles"]
    return [
        f"{r['name']} [{r['kind']}] {r['origin']}, {r['status']}"
        + (f" (#{r['profile_id']}, for {r['file_name']})" if r["profile_id"] else "")
        for r in found
    ]


def format_show(data: dict[str, Any]) -> list[str]:
    head = f"{data['name']} [{data['kind']}] {data['origin']}, {data['status']}"
    lines = [head, f"sha256 {data['sha256']}", data["text"].rstrip()]
    if data.get("preview"):
        lines += ["preview when proposed:", *format_preview(data["preview"])]
    return lines

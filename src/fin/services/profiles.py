"""Column profiles (SPEC-23 row 1) for the CLI (`fin profile`) and the Files screen: Claude
proposes a draft for a file whose headers fit no profile, fin shows what the file would load as
(`preview`, the load rolled back), and the user confirms or rejects it, and withdraws a confirmed
one (the lifecycle of `fin.proposals`). Each change is an audited run that backs up
`shared/dictionary.duckdb` first and writes its change row. The UI passes actor `user`.

A data-folder profile never takes a shipped profile's name (reading R1); a name is used once, so a
changed profile is a new proposal under a new name and the old one stays.
"""

import json
import re
from pathlib import Path
from typing import Any

from fin.actor import CLAUDE, label
from fin.audit.errors import LayoutUnknown, ProfileDraftInvalid, ProfileUnknown
from fin.audit.logger import Run
from fin.config import load_config
from fin.db.conn import connect, transaction, utcnow
from fin.diligence.bank import ingest_bank
from fin.diligence.sources import ingest_source
from fin.extract.profile_store import rows
from fin.extract.profiles import (
    DATA_FOLDER,
    KINDS,
    NAME,
    SHIPPED,
    Profile,
    load_profile,
    parse_profile,
    shipped_names,
)
from fin.ingest_read import GivenUnit
from fin.paths import dictionary_db_path
from fin.proposals import VERB, backed_up, changed, decision, store_decision
from fin.services.result import ActionResult, perform
from fin.wording import Worded

SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)


def preview(
    run: Run,
    company: str,
    path: Path,
    kind: str,
    profile: str | Profile | None,
    given: GivenUnit | None = None,
) -> dict[str, Any]:
    """What `path` loads as with `profile` (a name, a draft, or None: the one that fits best):
    the load in a transaction that is rolled back (`fin.diligence.preview`). Writes nothing."""
    config = load_config(run.root)
    if kind == "bank":
        loaded = ingest_bank(run, config, company, path, profile, dry=True)
    else:
        loaded = ingest_source(run, config, company, path, kind, profile, given=given, dry=True)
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
    """The preview as lines: header to field, unmapped, period, unit, first rows, checks."""
    lines = [f"{shown['file']} read as {shown['kind']} with profile {shown['profile']}:"]
    lines += [f"  {h['header']!r} -> {h['field'] or '(not mapped)'}" for h in shown["headers"]]
    if shown["unmapped"]:
        lines.append("not mapped: " + ", ".join(repr(h) for h in shown["unmapped"]))
    lines.extend(
        [
            f"period: {shown['period']} ({shown['first_date']} to {shown['last_date']})",
            f"unit: {shown['unit']} rupees per unit, from {shown['unit_from']}",
            f"first rows ({len(shown['first_rows'])}):",
        ]
    )
    lines += ["  " + ", ".join(f"{k}={v}" for k, v in row.items()) for row in shown["first_rows"]]
    checks = shown["checks"]
    lines.append(f"checks that do not tie: {len(checks)}")
    lines += [f"  {c['check_name']}: {c['finding']}" for c in checks]
    lines += [f"load: {line}" for line in shown["lines"]]
    return lines


def propose(
    root: Path,
    company: str,
    path: Path,
    kind: str,
    source: Path,
    name: str | None = None,
    *,
    via: str,
    actor: str,
    kept: dict[str, Any] | None = None,
) -> ActionResult:
    """`fin profile propose`: check Claude's draft, preview the file with it, store it proposed.
    `kept` gets the profile's name and the preview as data, for `--json`."""

    def body(run: Run) -> list[str]:
        profile = draft(name or source.stem, _read_draft(source), kind)
        if rows(run.root, name=profile.name):
            raise ProfileDraftInvalid(
                f"profile name {profile.name!r} is already used; a changed profile is proposed "
                "under a new name"
            )
        shown = preview(run, company, path, kind, profile)
        profile_id = _store(run, profile, company, path, shown)
        if kept is not None:
            kept.update(profile=profile.name, profile_id=profile_id, preview=shown)
        run.event("profile", f"proposed {profile.name} for {path.name}", context={"id": profile_id})
        return [
            f"profile {profile.name} (#{profile_id}) proposed; nothing loaded",
            *format_preview(shown),
            f"the user confirms it (fin profile confirm {profile.name}) or rejects it "
            f"(fin profile reject {profile.name}); then the file is loaded again",
        ]

    args = {"company": company, "path": str(path), "kind": kind, "from": str(source)}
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
        done = f"profile {row['name']} {target} by {label(decided['actor'])}"
        if target == "confirmed" and row["file_name"]:
            name, kind = row["file_name"], row["kind"]
            cli = f"; load {name} again (fin ingest {row['company']} {name} --kind {kind})"
            screen = (
                f"; load {name} again: choose {kind.replace('_', ' ')} in Load as on its row of "
                "the Files screen"
            )
            return [Worded(done + cli, done + screen)]
        return [done]

    return perform(root, command, {"profile": key, "via": via, "actor": actor}, body)


def decide_ids(
    root: Path, company: str, ids: list[int], *, target: str, via: str, actor: str
) -> ActionResult:
    """The Files screen's Confirm and Reject: one profile by its id (`company` is the screen's;
    a profile is shared by every company)."""
    [profile_id] = ids
    return decide(root, f"#{profile_id}", target, via=via, actor=actor)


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
    out["actor_label"] = label(str(row["actor"]))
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
    """The proposed profiles with their preview, oldest first (the Files screen)."""
    return [_shown(r) for r in rows(root, status="proposed", origin=DATA_FOLDER)]


def show(root: Path, key: str) -> dict[str, Any]:
    """One profile with its text (and the preview fin showed when it was proposed); `key` is a
    name, an #id, or the sha256 a loaded file recorded (`profile_sha256`): the text that file was
    read with, also a shipped profile's text from before an update. E107."""
    if SHA256.fullmatch(key):
        return _by_sha256(root, key)
    if key in shipped_names():
        return _shipped(key)
    return _shown(_proposed(root, key))


def _by_sha256(root: Path, sha256: str) -> dict[str, Any]:
    """The stored profile text with this sha256 (a shipped one is stored when a file first loads
    with it), else the shipped profile whose text has it now. E107."""
    found = [r for r in rows(root) if r["sha256"] == sha256]
    if found:
        return _shown(found[-1])
    shipped = [_shipped(name) for name in shipped_names()]
    now = [p for p in shipped if p["sha256"] == sha256]
    if not now:
        raise ProfileUnknown(f"no column profile has sha256 {sha256[:12]}... (fin profile list)")
    return now[0]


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

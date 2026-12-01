"""The data folder's templates (SPEC-23 row 6; docs/product.md, "Stored decisions"): a report's
template (`templates/report/<report>.qmd`: health, diligence, fdd), the data pack list
(`templates/data_pack.toml`, `fin requests`) and the inquiry checklist (`templates/inquiries.toml`,
`fin inquiry checklist`), kept for every company. Each is an item of the one lifecycle
(`fin.proposals`), table `data_templates` of shared/dictionary.duckdb:

- the agent proposes a text (`fin template propose`); fin checks it (`fin.services.templates`) and
  stores it with its hash. Nothing in the data folder changes yet.
- the user confirms it: fin backs up the file in the data folder and writes the confirmed text in
  its place; the version it replaces is withdrawn, its row and backup kept.
- the user withdraws a confirmed one: the file is backed up and removed; fin's own applies again.
- fin reads the data folder's file only while it is exactly the text the user confirmed. A file
  that is not (put there by hand or before templates were confirmed, edited or removed outside
  fin) stops the command that reads it (E606): no report or list changes without the user being
  told. With nothing proposed, `fin template confirm <name>` confirms the file as it is (`added`)
  and `fin template withdraw <name>` sets it aside (reading R103).
"""

import hashlib
from pathlib import Path
from typing import Any

from fin.actor import label
from fin.audit.errors import DataFolderNotWritable, TemplateChangeRefused, TemplateUnconfirmed
from fin.audit.logger import Run
from fin.db.conn import connect, utcnow
from fin.db.rows import fetch_dicts
from fin.paths import atomic_write, dictionary_db_path
from fin.proposals import VERB, backed_up, changed, decision, store_decision

REPORTS = ("health", "diligence", "fdd")
FILES = {
    **{name: Path("templates") / "report" / f"{name}.qmd" for name in REPORTS},
    "data_pack": Path("templates") / "data_pack.toml",
    "inquiries": Path("templates") / "inquiries.toml",
}
_FIELDS = ("name", "text", "sha256", "status", "actor", "on_request", "run_id", "created_at")


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def path_of(root: Path, name: str) -> Path:
    """The data folder's file of template `name`. E607 for an unknown name."""
    if name not in FILES:
        raise TemplateChangeRefused(f"no template {name[:40]!r}; one of {', '.join(FILES)}")
    return root / FILES[name]


def rows(root: Path, name: str | None = None) -> list[dict[str, Any]]:
    """The stored versions (of template `name`, or every one), oldest first."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    sql = "SELECT * FROM data_templates WHERE ? IS NULL OR name = ? ORDER BY template_id"
    with connect(path) as con:
        found = fetch_dicts(con, sql, [name, name])
    return [r | {"actor_label": label(str(r["actor"]))} for r in found]


def _one(found: list[dict[str, Any]], status: str) -> dict[str, Any] | None:
    return next((r for r in reversed(found) if r["status"] == status), None)


def _on_disk(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError) as exc:
        raise TemplateUnconfirmed(f"{path} cannot be read: {exc}").with_context(
            path=str(path)
        ) from exc


def state(root: Path, name: str) -> str:
    """ "fin's" (no file, nothing confirmed), "confirmed" (the file is the confirmed text) or
    "unconfirmed" (a file that is not, or a confirmed text whose file is gone)."""
    text = _on_disk(path_of(root, name))
    confirmed = _one(rows(root, name), "confirmed")
    if text is None and confirmed is None:
        return "fin's"
    ok = text is not None and confirmed is not None and confirmed["sha256"] == sha256_of(text)
    return "confirmed" if ok else "unconfirmed"


def shown(root: Path, name: str) -> dict[str, Any]:
    """Template `name` as the screens and `fin template list` give it: its file, whether it is in
    the data folder, its state (`state`), the file's hash and the hash of a version proposed."""
    path = path_of(root, name)
    try:
        text, found = _on_disk(path), state(root, name)
    except TemplateUnconfirmed:
        text, found = None, "unconfirmed"
    proposed = _one(rows(root, name), "proposed")
    return {"report": name, "path": str(path), "state": found,
            "from": "data folder" if path.is_file() else "shipped",
            "sha256": None if text is None else sha256_of(text),
            "proposed": None if proposed is None else proposed["sha256"]}  # fmt: skip


def applied(root: Path, name: str) -> Path | None:
    """The data folder's file of `name` when it is the text the user confirmed; None when fin's own
    applies. E606 for a file there that is not confirmed as it is, or a confirmed one removed."""
    found = state(root, name)
    if found == "unconfirmed":
        raise TemplateUnconfirmed(
            f"{FILES[name].as_posix()} in the data folder is not the text the user confirmed (put "
            "there by hand or before templates were confirmed, or changed outside fin); neither it "
            f"nor fin's own is used. The user confirms it as it is (fin template confirm {name}) "
            f"or sets it aside (fin template withdraw {name})"
        ).with_context(template=name)
    return path_of(root, name) if found == "confirmed" else None


def propose(run: Run, name: str, text: str, *, actor: str) -> dict[str, Any]:
    """Store `text` (checked by the caller) as the proposed version of `name`. E607 while another
    proposal of `name` waits."""
    path_of(run.root, name)
    if _one(rows(run.root, name), "proposed") is not None:
        raise TemplateChangeRefused(
            f"a version of {name} is already proposed: the user confirms or rejects it first"
        )
    return _insert(run, name, text, "proposed", actor)


def _insert(run: Run, name: str, text: str, status: str, actor: str) -> dict[str, Any]:
    row = {"name": name, "text": text, "sha256": sha256_of(text), "status": status,
           "actor": actor, "on_request": False, "run_id": run.run_id,
           "created_at": utcnow()}  # fmt: skip
    path = dictionary_db_path(run.root)
    copy = backed_up(run, path)
    marks = ", ".join("?" * len(_FIELDS))
    with connect(path, write=True) as con:
        con.execute(
            f"INSERT INTO data_templates ({', '.join(_FIELDS)}) VALUES ({marks})",  # noqa: S608
            [row[k] for k in _FIELDS],
        )
    action = "added" if status == "confirmed" else status
    changed(run, "template", name, action, actor, row, company=None, sha256=row["sha256"],
            backup_path=copy)  # fmt: skip
    run.event("templates", f"template {name} {action}")
    return row | {"actor_label": label(actor)}


def _move(run: Run, row: dict[str, Any], target: str, actor: str) -> dict[str, Any]:
    decided = decision(row, row["name"], target, actor, run.run_id, what="template",
                       refused=TemplateChangeRefused)  # fmt: skip
    store_decision(run, dictionary_db_path(run.root), "data_templates", "template_id", row,
                   decided, store="template", company=None)  # fmt: skip
    run.event("templates", f"template {row['name']} {target}")
    return row | decided | {"actor_label": label(decided["actor"])}


def _put(run: Run, path: Path, text: str | None) -> None:
    """Back up the data folder's file, then write `text` in its place (None: remove it)."""
    backed_up(run, path)
    try:
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(path, text)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot change {path}: {exc}") from exc


def decide(run: Run, name: str, target: str, *, actor: str) -> dict[str, Any]:
    """Move template `name` to `target` (`fin.proposals`) and put the data folder's file in line:
    confirm the proposed version (written in place of the file, the one it replaces withdrawn) or,
    with none proposed, the file as it is; reject the proposed version; withdraw the confirmed one
    or a file never confirmed (the file is removed, fin's own applies). E607 when nothing fits."""
    path, found = path_of(run.root, name), rows(run.root, name)
    proposed, confirmed = _one(found, "proposed"), _one(found, "confirmed")
    text = _on_disk(path)
    unconfirmed = text is not None and (confirmed is None or confirmed["sha256"] != sha256_of(text))
    if target == "confirmed" and proposed is None and unconfirmed and text is not None:
        if confirmed is not None:
            _move(run, confirmed, "withdrawn", actor)
        return _insert(run, name, text, "confirmed", actor)
    if target == "withdrawn" and (confirmed is None or unconfirmed) and text is not None:
        _put(run, path, None)
        if confirmed is not None:
            return _move(run, confirmed, "withdrawn", actor)
        return _insert(run, name, text, "withdrawn", actor)
    row = proposed if target in ("confirmed", "rejected") else confirmed
    if row is None:
        raise TemplateChangeRefused(
            f"template {name} has no version to {VERB.get(target, target)}; nothing changed"
        )
    done = _move(run, row, target, actor)
    if target == "confirmed":
        if confirmed is not None:
            _move(run, confirmed, "withdrawn", actor)
        _put(run, path, row["text"])
    elif target == "withdrawn":
        _put(run, path, None)
    return done

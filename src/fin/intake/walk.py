"""Walk a folder (or take one file) and name each file's kind; loads nothing.

Sub-folders are walked in name order, leaving out hidden files and what Office, macOS and Windows
leave behind (`fin.ingest_read.is_document`). A file with the size and time of the last run is not
read again; another is hashed, and only a new content is opened to find its kind
(`fin.intake.kinds`). A content fin could not name or has not loaded is looked at again when a
column profile was confirmed or withdrawn, a year was defined or fin was updated since (`tried`).
A link and a Google Docs or Sheets link file are listed, never followed, and a file Google Drive
has not downloaded is listed, never opened: reading it would download it.

A .zip archive is unpacked (`fin.intake.unpack`) into `dataroom/<company>/<sha256[:16]>/` in the
data folder and walked as part of the folder, to `MAX_DEPTH` archives deep; an archive and those
inside it share one `[dataroom] archive_limit_mb` budget."""

import hashlib
from collections.abc import Set
from dataclasses import dataclass, field, replace
from pathlib import Path

from fin import __version__
from fin.audit.errors import FileUnreadable, IntakeFolderInvalid
from fin.audit.logger import Run
from fin.config import Config
from fin.extract.profile_store import rows as profile_rows
from fin.extract.profiles import DATA_FOLDER
from fin.ingest_read import is_document
from fin.intake.kinds import ARCHIVE_SUFFIXES, FileKind, kind_of, unusable
from fin.intake.store import File, content_hash, not_here, unchanged
from fin.intake.unpack import Budget, unpack
from fin.paths import dataroom_dir
from fin.periods import Calendar

MAX_DEPTH = 3


@dataclass
class Walk:
    """What one run carries through the walk; `known`: the files of earlier runs by location;
    `loaded`: the contents loaded already."""

    run: Run
    config: Config
    company: str
    cal: Calendar
    known: dict[str, File]
    loaded: Set[str] = frozenset()
    files: list[File] = field(default_factory=list)
    kinds: dict[str, File] = field(default_factory=dict)
    tried: str = ""

    def __post_init__(self) -> None:
        names = [
            r["name"] for r in profile_rows(self.run.root, status="confirmed", origin=DATA_FOLDER)
        ]
        parts = (__version__, self.config.pdf_parser, *names, *map(str, self.cal.defined))
        self.tried = hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
        # A deleted content's own row comes first, so the row of a file that has it gives the kind.
        rows = sorted(self.known.values(), key=lambda f: f.reason != "deleted")
        self.kinds = {f.sha256: f for f in rows if f.sha256}


def taken_in(root: Path, path: Path) -> Path:
    """The file or folder given, resolved. E101 when it does not exist; E814 for a folder that
    holds the data folder `root`."""
    found = path.expanduser().resolve()
    if not found.exists():
        raise FileUnreadable(
            f"{path} does not exist; give the company's folder, or put its files in "
            "<data folder>/inbox/<company>/ (lower-case name)"
        )
    if found.is_dir() and root.resolve().is_relative_to(found):
        raise IntakeFolderInvalid(
            f"{found} holds the data folder {root}: give the company's own folder"
        ).with_context(folder=str(found))
    return found


def walk(state: Walk, path: Path) -> list[File]:
    """Every file at or under `path`. E003 when an archive cannot be unpacked."""
    if path.is_dir():
        _folder(state, path, "", 0, None)
    else:
        _entry(state, path, path.name, 0, None)
    return state.files


def _folder(state: Walk, folder: Path, shown: str, depth: int, budget: Budget | None) -> None:
    """Every entry under `folder`, shown as `shown` ("" at the top); `budget`: what archives found
    here may still unpack to (None outside any archive)."""
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise FileUnreadable(
            f"{folder}: {exc.strerror}. On a Mac, allow it in System Settings > Privacy & "
            "Security > Files and Folders for the app Claude Code runs in"
        ) from exc
    for entry in entries:
        if is_document(entry):
            _entry(state, entry, f"{shown}{entry.name}", depth, budget)


def _entry(state: Walk, entry: Path, name: str, depth: int, budget: Budget | None) -> None:
    if entry.is_symlink():
        _add(state, entry, name, None, unusable("link"))
    elif entry.is_dir():
        _folder(state, entry, f"{name}/", depth, budget)
    elif (reason := not_here(entry)) is not None:
        _add(state, entry, name, None, unusable(reason))
    else:
        _file(state, entry, name, depth, budget)


def _file(state: Walk, entry: Path, name: str, depth: int, budget: Budget | None) -> None:
    seen = state.known.get(str(entry))
    if seen is not None and seen.sha256 and unchanged(seen, entry):
        sha256 = seen.sha256
    else:
        try:
            sha256 = content_hash(entry)
        except OSError:
            _add(state, entry, name, None, unusable("unreadable"))
            return
    if entry.suffix.lower() in ARCHIVE_SUFFIXES:
        _archive(state, entry, name, depth, budget, sha256)
        return
    same = state.kinds.get(sha256)
    tried = state.tried
    if same is None or (
        same.tried != tried and (same.reason is not None or sha256 not in state.loaded)
    ):
        cal = Calendar(state.cal.start_month, state.cal.defined)
        kind = kind_of(entry, cal, state.run.root, addon=state.config.pdf_parser != "none")
    else:
        kind = FileKind(same.kind, same.profile, same.period, same.reason)
        tried = same.tried
    _add(state, entry, name, sha256, kind, tried)


def _archive(
    state: Walk, entry: Path, name: str, depth: int, budget: Budget | None, sha256: str
) -> None:
    """Unpack the archive (or find it unpacked) and walk what it holds with what is left of the
    budget."""
    if depth >= MAX_DEPTH:
        _add(state, entry, name, sha256, unusable("archive_depth", "archive"))
        return
    if budget is None:
        budget = Budget(state.config.archive_limit_mb * 1024 * 1024)
    target = dataroom_dir(state.run.root, state.company) / sha256[:16]
    reason = unpack(entry, target, budget)
    _add(state, entry, name, sha256, FileKind("archive", reason=reason))
    if reason is None:
        _folder(state, target, f"{name}/", depth + 1, budget)


def _add(
    state: Walk,
    entry: Path,
    name: str,
    sha256: str | None,
    kind: FileKind,
    tried: str | None = None,
) -> None:
    """Add the file; `tried`: what its kind was decided with, when that was an earlier run."""
    stat = entry.lstat()
    seen = state.known.get(str(entry))
    same = state.kinds.get(sha256) if sha256 else None
    file = File(
        str(entry), name, stat.st_size, stat.st_mtime_ns, sha256,
        kind.kind, kind.profile, kind.period, kind.reason, tried or state.tried,
        failure=same.failure if same else None,
        removed=same.removed if same else False,
    )  # fmt: skip
    if sha256:
        state.kinds[sha256] = file
    was = seen.sha256 if seen is not None and seen.sha256 != sha256 else None
    told = seen is not None and was is None and seen.reason == file.reason
    state.files.append(replace(file, was=was, told=told))

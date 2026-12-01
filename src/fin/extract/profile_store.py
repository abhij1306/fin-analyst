"""Column profiles in the data folder (SPEC-23 row 1): table `column_profiles` of
`shared/dictionary.duckdb`. A layout belongs to the system that printed it, so every company shares
them (reading R2).

A profile Claude proposed (`fin profile propose`, `fin.services.profiles`) is stored with its text
as 'proposed'; only one the user confirmed is used to read a file, with the shipped ones in
`templates/profiles/`. A shipped profile's text is stored here the first time a file is loaded
with it ('confirmed', actor `fin`), so the sha256 a source file records always resolves to the
text it was read with. A data-folder profile never takes a shipped profile's name (reading R1);
a changed profile is a new row under a new name.
"""

from pathlib import Path
from typing import Any

from fin.audit.errors import LayoutUnknown
from fin.db.conn import connect, remembered_file, transaction, utcnow
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.extract.profiles import (
    DATA_FOLDER,
    SHIPPED,
    Profile,
    load_profile,
    parse_profile,
    profiles_for,
    shipped_names,
)
from fin.paths import dictionary_db_path

Choice = str | Profile | None
FIN = "fin"


QUERY = """
SELECT * FROM column_profiles
WHERE ($name IS NULL OR name = $name) AND ($kind IS NULL OR kind = $kind)
  AND ($status IS NULL OR status = $status) AND ($origin IS NULL OR origin = $origin)
ORDER BY profile_id
"""


def rows(
    root: Path,
    *,
    name: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    origin: str | None = None,
) -> list[dict[str, Any]]:
    """The stored profiles with the given name, kind, status and origin (each: any when None), by
    id; none before `fin init`."""
    path = dictionary_db_path(root)
    if not path.is_file():
        return []
    params = {"name": name, "kind": kind, "status": status, "origin": origin}

    def read() -> list[dict[str, Any]]:
        with connect(path) as con:
            return fetch_dicts(con, QUERY, params)

    return remembered_file(path, ("profiles", repr(sorted(params.items()))), read)


def _parsed(row: dict[str, Any]) -> Profile:
    return parse_profile(row["name"], row["text"], DATA_FOLDER)


def confirmed(root: Path, kind: str) -> list[Profile]:
    """The user's confirmed profiles of `kind`, newest first."""
    found = rows(root, kind=kind, status="confirmed", origin=DATA_FOLDER)
    return [_parsed(r) for r in reversed(found)]


def named(root: Path | None, name: str) -> Profile:
    """The profile `name`: a shipped one, else a confirmed one in the data folder. E807 for a
    proposed, rejected or withdrawn one (with what to do) and for an unknown name."""
    if name in shipped_names() or root is None:
        return load_profile(name)
    found = rows(root, name=name, origin=DATA_FOLDER)
    if not found:
        return load_profile(name)
    row = found[-1]
    if row["status"] == "proposed":
        raise LayoutUnknown(
            f"column profile {name!r} is proposed, not confirmed: the user confirms it first "
            f"(fin profile confirm {name}), or rejects it (fin profile reject {name})"
        )
    if row["status"] != "confirmed":
        raise LayoutUnknown(
            f"column profile {name!r} was {row['status']}; propose a new one under a new name"
        )
    return _parsed(row)


def candidates(root: Path | None, kind: str, choice: Choice) -> list[Profile]:
    """The profiles to read a file of `kind` with: the draft or named one, else the confirmed
    ones (`root`: the data folder; None: none) and then the shipped ones. E807 for a profile of
    another kind."""
    if choice is None:
        stored = confirmed(root, kind) if root is not None else []
        return [*stored, *profiles_for(kind)]
    profile = choice if isinstance(choice, Profile) else named(root, choice)
    if profile.kind != kind:
        raise LayoutUnknown(f"column profile {profile.name!r} reads {profile.kind}, not {kind}")
    return [profile]


def remember(root: Path, run_id: str, profile: Profile) -> None:
    """Store a shipped profile's text the first time a file is loaded with it."""
    if profile.origin != SHIPPED:
        return
    ensure_database(dictionary_db_path(root), "dictionary")
    with connect(dictionary_db_path(root), write=True) as con, transaction(con):
        known = con.execute(
            "SELECT 1 FROM column_profiles WHERE name = ? AND sha256 = ?",
            [profile.name, profile.sha256],
        ).fetchone()
        if known is None:
            con.execute(
                "INSERT INTO column_profiles (name, kind, text, sha256, origin, status, actor, "
                "on_request, run_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'confirmed', ?, false, ?, ?)",
                [profile.name, profile.kind, profile.text, profile.sha256, SHIPPED, FIN, run_id,
                 utcnow()],
            )  # fmt: skip

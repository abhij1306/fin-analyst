"""A data-folder template the user has confirmed (fin.data_templates): written, then confirmed as
it is, as `fin template confirm <name>` does for a file put there by hand."""

from pathlib import Path

from fin.actor import USER
from fin.audit.logger import Run
from fin.data_templates import decide, path_of
from fin.db.schema import ensure_database
from fin.paths import dictionary_db_path


def confirmed_file(root: Path, name: str, text: str) -> Path:
    path = path_of(root, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    ensure_database(dictionary_db_path(root), "dictionary")
    decide(Run("template", {}, root), name, "confirmed", actor=USER)
    return path

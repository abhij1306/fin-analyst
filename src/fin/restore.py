"""`fin restore <company> [<run_id>]`: the way back. Every backup (`fin.backup`) holds a company's
database as it was before one command; `backups` lists them, `restore` puts one back. The
database as it is now is backed up first, so a restore can itself be undone. Files a delete
removed come back with it; the shared dictionary, the playbook and the audit log are not changed."""

import contextlib
from pathlib import Path

from fin.audit.errors import ActionInvalid, DatabaseDamaged, not_written
from fin.audit.logger import Run
from fin.backup import CHANGED_ONLY, backup, clone, copies
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.paths import audit_db_path, backups_dir, company_db_path, temp_name


def backups(root: Path, company: str) -> list[dict[str, str]]:
    """The company's backups, newest first: run_id, when, and the command it was made before."""
    with connect(audit_db_path(root)) as con:
        commands = dict(con.execute("SELECT DISTINCT run_id, command FROM runs").fetchall())
    names = [copy.parents[1].name for copy in copies(company_db_path(root, company))]
    return [
        {
            "run_id": name,
            "when": f"{name[:4]}-{name[4:6]}-{name[6:8]} {name[9:11]}:{name[11:13]} UTC",
            "before": f"fin {commands[name]}" if name in commands else "an update of fin",
        }
        for name in names
    ]


def restore(run: Run, company: str, run_id: str) -> list[str]:
    """Put the company's database back as it was before run `run_id`, and any file that run
    removed. The database stays locked from its backup to its replacement, so no other command's
    change is lost. E008 for a run with no backup of the company; E501 while another command has
    it open."""
    if run_id not in [found["run_id"] for found in backups(run.root, company)]:
        raise ActionInvalid(
            f"no backup {run_id!r} of {company}; `fin restore {company}` lists them"
        )
    path, folder = company_db_path(run.root, company), backups_dir(run.root) / run_id
    undo = f"{company} had no database, so there is nothing to go back to"
    database, wal = Path("companies", path.name), Path("companies", f"{path.name}.wal")
    with contextlib.ExitStack() as held:
        if path.is_file():
            with contextlib.suppress(DatabaseDamaged):
                held.enter_context(connect(path, write=True, rules=False))
            backup(run.root, path, run)
            undo = f"to undo this: `fin restore {company} {run.run_id}`"
        (run.root / wal).unlink(missing_ok=True)
        _put(folder / database, path)
    if (folder / wal).is_file():
        _put(folder / wal, run.root / wal)
    for copy in sorted(p for p in folder.rglob("*") if p.is_file()):
        place = copy.relative_to(folder)
        if len(place.parts) > 1 and place.parts[0] not in CHANGED_ONLY:
            _put(copy, run.root / place)
    ensure_database(path, "company")
    run.event("restore", f"{company}: restored from backups/{run_id}/")
    return [
        f"{company} is as it was before run {run_id}; everything loaded or decided since is undone",
        "not changed: label mappings in the shared dictionary, the playbook and the audit log",
        undo,
    ]


def _put(copy: Path, target: Path) -> None:
    """Copy `copy` to `target` in one step."""
    temp = temp_name(target)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        clone(copy, temp)
        temp.replace(target)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise not_written(f"cannot restore {target} from {copy}", exc) from exc

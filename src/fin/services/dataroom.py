"""The data-room intake as a service (SPEC-13): scan a folder into the plan, approve its rows, load
the approved ones. `fin dataroom scan|approve|load` call these;
approving is the user's decision."""

from pathlib import Path
from typing import Any

from fin.audit.errors import DataroomPlanMissing
from fin.audit.logger import Run
from fin.config import load_config
from fin.dataroom.load import approve, load, use_copy
from fin.dataroom.scan import PlanRow, read_plan, scan
from fin.services.ingest import outcome_object
from fin.services.result import ActionResult, perform
from fin.wording import nothing_approved_to_load


def plan_rows(root: Path, company: str) -> list[PlanRow]:
    """The company's plan; empty when it has none."""
    try:
        return read_plan(root, company)
    except DataroomPlanMissing:
        return []


def scan_folder(
    root: Path,
    company: str,
    folder: Path,
    *,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin dataroom scan`: add what is new in `folder` to the plan. Loads nothing."""

    def body(run: Run) -> list[str]:
        found = scan(run, load_config(run.root), company, folder)
        return [
            f"scanned {found.folder}: {found.new} new in the plan, "
            f"{found.duplicates} new duplicate paths"
        ]

    args = {"company": company, "folder": str(folder), "via": via, "actor": actor}
    return perform(root, "dataroom scan", args, body)


def approve_rows(
    root: Path, company: str, ids: list[int], *, via: str, actor: str, undo: bool = False
) -> ActionResult:
    """`fin dataroom approve [--undo]`: the user's choice of rows to load."""

    def body(run: Run) -> list[str]:
        rows = approve(run, company, ids, undo=undo)
        return [
            f"[{r.file_id}] {r.path}: {'approved' if r.approved else 'not approved'}" for r in rows
        ]

    args = {"company": company, "ids": ids, "undo": undo, "via": via, "actor": actor}
    return perform(root, "dataroom approve", args, body)


def use_source(
    root: Path, company: str, ids: list[int], *, path: str, via: str, actor: str
) -> ActionResult:
    """`fin dataroom source` and the plan's Use as source: the user's choice of the copy a row
    loads from, one of its duplicates (`fin.dataroom.load.use_copy`)."""
    [file_id] = ids

    def body(run: Run) -> list[str]:
        row = use_copy(run, company, file_id, path)
        return [f"[{row.file_id}] {row.path}: the source; duplicates: {'; '.join(row.duplicates)}"]

    args = {"company": company, "file_id": file_id, "path": path, "via": via, "actor": actor}
    return perform(root, "dataroom source", args, body)


def load_plan(
    root: Path,
    company: str,
    *,
    via: str,
    actor: str,
    kept: dict[str, Any] | None = None,
) -> ActionResult:
    """`fin dataroom load`: every approved row not loaded yet, under one run id, one line per
    file; the shared metrics are rebuilt when something was loaded. `kept` gets each file's
    outcome as an object (`files`), for `--json`."""
    shown: dict[str, Any] = {} if kept is None else kept

    def body(run: Run) -> list[str]:
        done = load(run, load_config(run.root), company)
        shown["files"] = [
            outcome_object(company, Path(row.path), out)
            | {"file": row.path, "kind": row.load_kind[0]}
            for row, _, out in done
        ]
        if not done:
            return [nothing_approved_to_load()]
        lines = [
            f"[{i}/{len(done)}] {row.path}: {out.text}" for i, (row, _, out) in enumerate(done, 1)
        ]
        return lines

    return perform(root, "dataroom load", {"company": company, "via": via, "actor": actor}, body)

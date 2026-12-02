"""`fin update` as a recorded action. `fin doctor`'s checks are `fin.doctor.run_checks`."""

from pathlib import Path

from fin.audit.logger import Run
from fin.services.result import ActionResult, perform
from fin.update import update


def update_fin(root: Path, *, via: str, actor: str) -> ActionResult:
    """`fin update`: back up the databases, pull, sync, refresh the metrics and run `fin doctor`.
    A doctor that fails ends the run with exit 1: a Refused that keeps the lines (its failed
    checks and run id)."""

    def body(run: Run) -> list[str]:
        problems = update(run)
        if run.failed:
            return [*problems, f"update finished; fin doctor failed (update run_id {run.run_id})"]
        return ["update finished"]

    return perform(root, "update", {"via": via, "actor": actor}, body)

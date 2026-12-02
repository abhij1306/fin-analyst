"""The reconciliations the CLI and the web UI share: `fin reconcile <company>` and the Differences
screen's Run the reconciliations job run every reconciliation whose inputs are loaded
(`fin.reconcile.run_all`). The run's arguments record `via` ("cli" or "ui") and `actor`."""

from pathlib import Path

from fin.audit.logger import Run
from fin.reconcile import run_all
from fin.reconcile.format import format_result
from fin.services.result import ActionResult, Progress, perform


def run_reconciliations(
    root: Path, company: str, *, via: str, actor: str, progress: Progress | None = None
) -> ActionResult:
    """Every reconciliation whose inputs are loaded, then the confirmed saved compare checks, one
    line each, and the ones that could not run. E840 when none ran; E803 without an open
    engagement. Differences are queried, never fixed."""

    def body(run: Run) -> list[str]:
        if progress is not None:
            progress(f"running the reconciliations of {company}")
        results, not_run = run_all(run, company, None)
        lines = [line for result in results for line in format_result(result).splitlines()]
        return lines + [f"not run: {message}" for message in not_run]

    args = {"company": company, "name": None, "period": None, "via": via, "actor": actor}
    return perform(root, "reconcile", args, body)

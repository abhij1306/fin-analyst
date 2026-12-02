"""The forensic actions (SPEC-18): run the tests and read their status and flags. A run is an
audited run with its CLI command's name; the run's arguments record `via` ("cli" or "page") and
`actor`."""

from pathlib import Path
from typing import Any

from fin.audit.logger import Run
from fin.forensic import run as forensic_run
from fin.forensic import status
from fin.services.result import ActionResult, perform


def run_tests(
    root: Path,
    company: str,
    test: str | None = None,
    period: str | None = None,
    *,
    via: str,
    actor: str,
) -> ActionResult:
    """`fin forensic run`: E803 without an open engagement; E991 for an unknown test or period."""

    def body(run: Run) -> list[str]:
        results = forensic_run.run_tests(run, root, company, test, period)
        return [forensic_run.log_line(r) for r in results]

    args = {"company": company, "test": test, "period": period, "via": via, "actor": actor}
    return perform(root, "forensic run", args, body)


def read_status(run: Run, root: Path, company: str) -> list[dict[str, Any]]:
    """`fin forensic status`: each test and period with its state."""
    return [{**row, "text": status.state_text(row)} for row in status.status(run, root, company)]


def read_flags(run: Run, root: Path, company: str, **filters: Any) -> list[dict[str, Any]]:
    """`fin forensic flags`."""
    return status.flags(run, root, company, **filters)

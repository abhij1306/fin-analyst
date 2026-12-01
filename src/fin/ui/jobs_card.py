"""The Jobs card every screen with background jobs shows: the company's latest jobs and how each
action is named. No web framework here, so a screen module imports it without the ui extra."""

from pathlib import Path
from typing import Any

from fin.services.jobs import list_jobs

LABELS = {
    "export": "Export to Excel",
    "databook": "Build the databook",
    "addon": "Install a PDF add-on",
    "ingest": "Ingest",
    "load": "Load as",
    "reingest": "Re-ingest",
    "unit": "Load with the unit",
    "dataroom-scan": "Scan a data room",
    "dataroom-load": "Load the approved files",
    "report": "Make a report",
    "dashboard": "Build the dashboard",
    "update": "Update fin",
    "rerun": "Run a question again",
    "forensic-run": "Run the forensic tests",
    "reconcile": "Run the reconciliations",
}


def jobs_card(root: Path, company: str) -> dict[str, Any]:
    """What the Jobs card shows: the company's latest jobs (company "" before any company exists:
    the install's own) and how each action is named. Every screen with the card uses this."""
    return {"jobs": list_jobs(root, company), "job_labels": LABELS}

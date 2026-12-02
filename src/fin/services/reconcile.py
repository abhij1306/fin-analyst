"""The reconciliations as a service: `fin reconcile <company>` runs every reconciliation whose
inputs are loaded
(`fin.reconcile.run_all`). The run's arguments record `via` ("cli" or "page") and `actor`."""

from typing import Any

from fin.diligence import recon
from fin.reconcile.format import format_result


def result_text(result: dict[str, Any]) -> str:
    """One reconciliation's result in words."""
    return recon.format_result(result) if result["name"] == recon.NAME else format_result(result)

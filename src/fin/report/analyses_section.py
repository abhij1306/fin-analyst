"""The reports' analyses section: every analysis table of `fin.diligence.analysis_tables` marked
for the report (`reports` for the diligence and FDD reports, `health` for the health report),
read by `fin.diligence.analyses.read` and formatted as Markdown tables. Each table names its basis
and the playbook rules it read; each row carries its evidence class; a missing figure is n/a, never
0; customers are tokens. A table with no rows is named in one closing line, never dropped
silently. Describes, never judges: no narrative placeholder, no references to type.
"""

from typing import Any

from fin.config import Display
from fin.diligence import analyses
from fin.display import money
from fin.report.tables import table

INTRO = (
    "From the registers, trial balances and statements of the latest engagement (money in the "
    "report's unit). Core, pass-through and non-customer revenue are separate segments; the class "
    "column is each row's evidence (confirmed, management, inference or open)."
)


def analyses_section(tables: list[dict[str, Any]] | None, display: Display) -> str:
    """The section as Markdown (empty when no table has a row)."""
    tables = tables or []
    shown = [t for t in tables if t["rows"]]
    if not shown:
        return ""
    parts = ["## Analyses", INTRO]
    for t in shown:
        heads, rows = analyses.shown(t, lambda value: money(value, display))
        parts.append(f"### {t['title']}\n\n{analyses.caption(t)}\n\n" + table(heads, rows, ""))
    empty = [t["title"] for t in tables if not t["rows"]]
    if empty:
        parts.append(f"No rows in the loaded data: {', '.join(empty)}.")
    return "\n\n".join(parts)

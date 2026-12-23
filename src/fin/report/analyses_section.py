"""The report's Analyses section: every analysis table of `fin.diligence.analysis_tables` marked for
the report, read by `fin.diligence.analyses.read` and formatted as Markdown tables. Each table names
its basis and the playbook rules it read; each row carries its evidence class; a missing figure is
n/a, never 0; customers are tokens. A long table shows its largest rows and names its databook
sheet. A table with no rows is named in one closing line, never dropped silently.
"""

from typing import Any

from fin.config import Display
from fin.diligence import analyses
from fin.diligence.analysis_tables import BY_NAME
from fin.display import number, shown
from fin.report.tables import largest, sheet, table

TOP = 12


def analyses_section(tables: list[dict[str, Any]], display: Display) -> str:
    """The section as Markdown (empty when no table has a row)."""
    filled = [t for t in tables if t["rows"]]
    if not filled:
        return ""
    parts = [
        "From the registers, trial balances and statements of the latest engagement. Core, "
        f"pass-through and non-customer revenue are separate segments. Amounts are in "
        f"{display.unit_label}."
    ]
    for t in filled:
        by = next(iter(BY_NAME[t["name"]].money), "")
        rows, more = largest(t["rows"], by, sheet(t["title"]), TOP) if by else (t["rows"], "")
        heads, cells = analyses.shown(
            t | {"rows": rows}, lambda value: number(shown(value, display), display, blank="n/a")
        )
        text = table(heads, cells, "", sheet(t["title"]))
        parts.append(f"### {t['title']}\n\n{analyses.caption(t)}\n\n{text}{more}")
    empty = [t["title"] for t in tables if not t["rows"]]
    if empty:
        parts.append(f"No rows in the loaded data: {', '.join(empty)}.")
    return "\n\n".join(parts)

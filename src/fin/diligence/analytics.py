"""`fin analytics <company>`: every analysis table marked `analytics` in
`fin.diligence.analysis_tables` (customer concentration and depth, retention on each basis, the
retention bridge and run-rate, cohorts, sector mix, products and price/volume/mix, revenue by class,
the named margins, revenue by fiscal half with the stub against the same months a year before, the
top customer trail and profile, and the fixed-asset views), each with its basis and the playbook
rules it read, then the period-end revenue (SPEC-20).

Everything is SQL on the views of the latest engagement; this module reads them through
`fin.diligence.analyses` and formats the text. Customers are tokens. Nothing here changes data.
"""

from typing import Any

from fin.audit.errors import AnalyticsUnavailable
from fin.audit.logger import Run
from fin.diligence import analyses
from fin.diligence.engagement import company_database, rupees
from fin.forensic import measures

LOADED = """
SELECT (SELECT count(*) FROM sales_lines WHERE period IS NOT NULL)
    + (SELECT count(*) FROM fixed_assets_current)
"""


def collect(run: Run, company: str) -> dict[str, Any]:
    """The analysis tables of the latest engagement and the period-end revenue. E869 when it has
    no sales register line and no fixed-asset register."""
    with company_database(run, company) as con:
        found = con.execute(LOADED).fetchone()
        if not found or not found[0]:
            raise AnalyticsUnavailable(
                f"{company} has no sales register lines and no fixed-asset register in an "
                f"engagement; nothing to analyse. Open an engagement (`fin engagement open "
                f"{company}`) and load the registers (`fin ingest {company} <file> --kind "
                "registers` or `--kind fixed_assets`)"
            )
        return {
            "analyses": analyses.read(con, run.root, company, "analytics"),
            "period_end": measures.rows(con, run.root, company),
        }


def format_report(company: str, data: dict[str, Any]) -> str:
    out = [f"{company}: analyses of the latest engagement (Amount in Rs; class is the evidence)"]
    out += analyses.text_lines(data["analyses"], rupees)
    out.append("period-end revenue (invoiced in the last month and the last days of each period):")
    out += [f"  {line}" for line in measures.lines(data["period_end"])]
    return "\n".join(out)

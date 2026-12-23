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
from fin.config import Display
from fin.diligence import analyses
from fin.diligence.engagement import company_database
from fin.display import money, number
from fin.forensic import measures
from fin.output.as_json import dumps
from fin.output.listed import cut_note, fitting

LOADED = """
SELECT (SELECT count(*) FROM sales_lines WHERE period IS NOT NULL)
    + (SELECT count(*) FROM fixed_assets_current)
"""


def collect(
    run: Run, company: str, names: list[str] | None = None, display: Display | None = None
) -> dict[str, Any]:
    """The analysis tables of the latest engagement (only `names` when given; in the display unit
    when given, else in rupees) and the period-end revenue, in rupees. E869 when it has no sales
    register line and no fixed-asset register, or none of the tables is called a name given."""
    with company_database(run, company) as con:
        found = con.execute(LOADED).fetchone()
        if not found or not found[0]:
            raise AnalyticsUnavailable(
                f"{company} has no sales register lines and no fixed-asset register in an "
                f"engagement; nothing to analyse. Open an engagement (`fin engagement open "
                f"{company}`) and load the registers (`fin ingest {company} <file> --kind "
                "registers` or `--kind fixed_assets`)"
            )
        chosen = frozenset(names) if names else None
        tables = analyses.read(con, run.root, company, "analytics", display, chosen)
        if unknown := sorted(set(names or ()) - {t["name"] for t in tables}):
            raise AnalyticsUnavailable(
                f"{company} has no analysis table {', '.join(unknown)}; `fin analytics {company}` "
                "lists the ones it has"
            )
        return {"analyses": tables, "period_end": [] if names else measures.rows(con)}


def listed(data: dict[str, Any]) -> dict[str, Any]:
    """The collected data with each table's name, title and number of rows only."""
    tables = [
        {"name": t["name"], "title": t["title"], "row_count": len(t["rows"])}
        for t in data["analyses"]
    ]
    return {**data, "analyses": tables}


def brief_tables(data: dict[str, Any]) -> dict[str, Any]:
    """The collected data with each table's first rows that fit (`fin.output.listed`), and a note
    on a table that has more."""
    tables = []
    for table in data["analyses"]:
        rows = table["rows"]
        shown = fitting([dumps(row) for row in rows])
        note = {"note": cut_note(shown, len(rows))} if shown < len(rows) else {}
        tables.append({**table, "rows": rows[:shown], **note})
    return {**data, "analyses": tables}


def format_report(company: str, data: dict[str, Any], display: Display) -> str:
    """The report as text, from `collect` with the same display."""
    out = [
        f"{company}: analyses of the latest engagement (money in {display.unit_label}; class is "
        "the evidence)"
    ]
    if data["analyses"] and "rows" not in data["analyses"][0]:
        out += [f"  {t['name']}: {t['title']} ({t['row_count']} rows)" for t in data["analyses"]]
        out.append(f"the rows of a table: `fin analytics {company} <name>`; all: `--full`")
    else:
        out += analyses.text_lines(data["analyses"], lambda value: number(value, display))
    if data["period_end"]:
        out.append(
            "period-end revenue (invoiced in the last month and the last days of each period):"
        )
        lines = measures.lines(data["period_end"], lambda v: money(v, display))
        out += [f"  {line}" for line in lines]
    return "\n".join(out)

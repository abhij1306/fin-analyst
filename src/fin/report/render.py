"""`fin report <company>`: the health report, one `Kind` of `fin.report.kinds` (stub, lint, render,
audit row).

Files, in `reports/<company>/<scope>/` in the data folder:
- `narrative.md`: written as a stub on the first run (one `## <section>` heading per section);
  Claude fills it with `/report`.
- `health.html`, `health.docx`, `health.pdf` (Typst): the report.
- `report_data.json`: every value the report used, the narrative references with their values, and
  the data hash.

The report: a summary of key metrics (both scopes where present; the rule report_key_metrics), one
section per metric category (trend table and a chart; `fin.report.sections`), the latest quarters
(when quarters are loaded), a peer comparison (with `--peers`), findings, data coverage, and
appendices: condensed statements, metric definitions and the facts behind the figures (the tables'
and the narrative references'). A section with no data is
left out. The narrative's own sections (a heading that is no section) come after Data coverage. The
template is the data folder's `templates/report/health.qmd` when there is one (E605 when it does not
render), else the shipped one.
"""

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin.audit.errors import DependencyMissing, ReportRenderFailed
from fin.config import Display
from fin.db.conn import no_company_message
from fin.db.schema import ensure_database
from fin.display import convert
from fin.paths import company_db_path
from fin.report.analyses_section import analyses_section
from fin.report.chart import line_chart
from fin.report.data import CHARTS, collect, data_hash, fact_row
from fin.report.kinds import PLACEHOLDER, Built, Kind
from fin.report.lint import REFERENCE, lint, references, split_with_extras, strip_comments
from fin.report.sections import (
    SHIPPED,
    Template,
    category_rows,
    check_extras,
    extra_block,
    outline,
    report_titles,
    shipped_template,
)
from fin.report.tables import (
    coverage_tables,
    definitions_table,
    fact_text,
    facts_table,
    findings_table,
    is_times,
    label,
    metric_value_text,
    peers_table,
    quarters_table,
    statements_tables,
    summary_tables,
    trend_table,
)


def titles(data: dict[str, Any]) -> dict[str, str]:
    """Every section title of this report by key (`fin.report.sections`)."""
    return report_titles(data["section_titles"])


def sections(data: dict[str, Any]) -> list[str]:
    """The narrative sections this report has, in order."""
    keys = ["summary"]
    keys += [key for key in data["section_titles"] if category_rows(data, key)]
    if data["quarters"]:
        keys.append("quarters")
    if data["peers"]:
        keys.append("peers")
    return [*keys, "findings", "coverage"]


def _shows(section: dict[str, Any]) -> str:
    """The comment under a stub heading: what its table shows, with each metric's definition."""
    if not section["metrics"]:
        return ""
    lines = [f"- {m['label']} ({m['metric']}): {m['definition']}" for m in section["metrics"]]
    text = "\n".join(lines).replace("--", "- -")
    return f"<!-- What this section's table shows:\n{text}\n-->\n"


def stub(company: str, scope: str, data: dict[str, Any]) -> str:
    """The narrative stub: instructions in an HTML comment, then one heading per section, each
    with the metrics and definitions its table shows (`fin.report.sections.outline`)."""
    metrics = ", ".join(sorted(data["metrics"]))
    accounts = ", ".join(sorted({row["account"] for row in data["facts"]}))
    headings = "\n\n".join(f"## {s['title']}\n{_shows(s)}" for s in outline(data, sections(data)))
    key_rows = ", ".join(
        name if kind == "metric" else f"fact:{name}" for kind, name in data["key_rows"]
    )
    quarters = ", ".join(data["quarters"]) or "none"
    return f"""<!--
Narrative for the {company} ({scope}) health report. Write a few sentences under each heading, then
run `uv run fin report {company}` to render. The report already has the tables and charts; the
narrative describes what they show.

Rules (checked before rendering):
- Describe, don't judge: no recommendations, ratings, or buy/sell language.
- Never type a number. Write a reference and the renderer fills in the value:
    {{{{metric:<metric>:<period>}}}}   e.g. {{{{metric:ebitda_margin:FY25}}}}
    {{{{fact:<account>:<period>}}}}    e.g. {{{{fact:revenue:FY25}}}}
  Periods are fiscal years (FY25) or quarters (FY26-Q1) and may be written as plain text. Any
  other digit, including list numbers, stops the render with E602. Use bullet lists.
- Keep the headings as they are. Use ### for sub-headings. Under each heading a comment lists the
  metrics its table shows, with their definitions: describe those.
- A section of your own: add a heading `## <Title>` (no digits) with its text; it renders after
  the fixed sections and is checked like the rest.
- This comment is not rendered.

Summary table (rule report_key_metrics): {key_rows}
Years: {", ".join(data["years"])}
Quarters: {quarters}
Metrics: {metrics}
Accounts: {accounts}
-->

{headings}"""


def substitute(text: str, data: dict[str, Any], display: Display) -> tuple[str, dict[str, str]]:
    """Replace every reference with its value. Raises E601 for a reference to an unknown metric,
    account or period. A value that is missing (NULL metric, no fact that period) becomes "n/a"."""
    values: dict[str, str] = {}
    problems: list[str] = []
    accounts = {row["account"] for row in data["facts"]}
    for number, line in enumerate(text.splitlines(), start=1):
        for match in REFERENCE.finditer(line):
            kind, name, period = match.groups()
            if period not in data["periods"]:
                problems.append(f"line {number}: {match.group()}: no {period} data")
            elif kind == "metric" and name not in data["metrics"]:
                problems.append(f"line {number}: {match.group()}: no metric {name}")
            elif kind == "fact" and name not in accounts:
                problems.append(f"line {number}: {match.group()}: no account {name}")
            elif kind == "metric":
                value = data["metrics"][name].get(period)
                values[match.group()] = metric_value_text(data, name, value, display)
            else:
                values[match.group()] = fact_text(fact_row(data, name, period), display)
    if problems:
        raise ReportRenderFailed(
            "the narrative has references that cannot be filled:\n"
            + "\n".join(f"  {problem}" for problem in problems)
        )
    return REFERENCE.sub(lambda match: values[match.group()], text), values


def _chart(data: dict[str, Any], category: str, display: Display) -> str | None:
    """The category's chart as SVG (its CHARTS metrics with at least two values in the years
    shown), or None."""
    years = data["years"][-data["shown"]["years"] :]
    names = [m for m in CHARTS.get(category, []) if m in data["metrics"]]
    series = [(label(data, m), [data["metrics"][m].get(y) for y in years]) for m in names]
    series = [(n, values) for n, values in series if sum(v is not None for v in values) > 1]
    if len(years) < 2 or not series:
        return None
    unit = data["metric_info"][names[0]]["unit"]
    scale = Decimal(100) if unit == "ratio" and not is_times(data, names[0]) else Decimal(1)
    plotted = [
        (name, [None if v is None else float(v * scale) for v in values]) for name, values in series
    ]
    if unit == "rupees":
        plotted = [
            (name, [None if v is None else float(v) for v in convert(values, display)])
            for name, values in series
        ]
        prefix, suffix = "", f" {display.unit_label}"
    elif unit == "rupees_per_share":
        prefix, suffix = "₹", ""
    else:
        prefix, suffix = (
            "",
            {"days": " days", "count": "", "quantity": "", "per_unit": ""}.get(
                unit, "%" if scale == 100 else "x"
            ),
        )

    def tick(value: float) -> str:
        return f"{'-' if value < 0 else ''}{prefix}{abs(value):,.4g}{suffix}"

    return line_chart(years, plotted, tick)


def _section(*parts: str) -> str:
    """Report blocks joined by blank lines; empty ones (no narrative, no chart) left out."""
    return "\n\n".join(part for part in parts if part)


def category_section(
    data: dict[str, Any], key: str, narrative: str, display: Display, charts: dict[str, str]
) -> str:
    """Heading, narrative, trend table and chart of one category."""
    years = data["years"][-data["shown"]["years"] :]
    svg = _chart(data, key, display)
    picture = ""
    if svg is not None:
        name = f"chart-{key}.svg"
        charts[name] = svg
        picture = f"![{titles(data)[key]}, {years[0]} to {years[-1]}]({name}){{width=100%}}"
    return _section(
        f"## {titles(data)[key]}",
        narrative,
        trend_table(data, category_rows(data, key), years, display),
        picture,
    )


def _narrative_sections(
    filled: str, data: dict[str, Any]
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """The narrative split by section key, and its own sections ((title, text) of each heading
    that is no section title, shipped or this report's). Raises when a section this report does
    not have has text."""
    known = {**SHIPPED, **titles(data)}
    texts, extras = split_with_extras(filled, known)
    present = sections(data)
    absent = [known[key] for key in texts if key not in present and texts[key]]
    if absent:
        raise ReportRenderFailed(
            f"the narrative has text under {', '.join(repr(t) for t in absent)}, which this report "
            "does not have (no data for it, or no --peers); remove it or add what it needs"
        )
    return texts, extras


def _blocks(
    data: dict[str, Any],
    texts: dict[str, str],
    extras: list[tuple[str, str]],
    display: Display,
    charts: dict[str, str],
) -> dict[str, str]:
    """The report's optional sections (metric sections, quarters, peers, the narrative's own) as
    text; chart SVGs are added to `charts`."""
    present = sections(data)
    blocks = {
        "categories": "\n\n".join(
            category_section(data, key, texts.get(key, ""), display, charts)
            for key in data["section_titles"]
            if key in present
        ),
        "extra": extra_block(extras),
    }
    if "quarters" in present:
        blocks["quarters"] = _section(
            f"## {titles(data)['quarters']}",
            texts.get("quarters", ""),
            "Quarters loaded from results statements (fiscal year April to March: Q1 ends in "
            "June). Growth is on the same quarter a year before unless it says the previous "
            "quarter; last four quarters (TTM) need four consecutive quarters.",
            quarters_table(data, display),
        )
    blocks["analyses"] = analyses_section(data["analyses"], display)
    if "peers" in present:
        blocks["peers"] = _section(
            f"## {titles(data)['peers']}", texts.get("peers", ""), peers_table(data, display)
        )
    return blocks


def build(
    company: str,
    scope: str,
    display: Display,
    narrative: str,
    data: dict[str, Any],
    template: Template | None = None,
) -> Built:
    """Fill `template` (the shipped one when None) with the data and the (already linted)
    narrative. E605 when the data folder's template has a placeholder fin does not fill or no
    place for the narrative's own sections."""
    template = template or shipped_template("health")
    filled, references = substitute(strip_comments(narrative), data, display)
    texts, extras = _narrative_sections(filled, data)
    check_extras(template, extras)
    charts: dict[str, str] = {}
    blocks = _blocks(data, texts, extras, display, charts)
    tables = {
        "summary": summary_tables(data, display),
        "findings": findings_table(data, display),
        "statements": statements_tables(data, display),
        "definitions": definitions_table(data),
        "facts": facts_table(data, display),
        **coverage_tables(data),
    }
    fields = {
        "title": f"{company}: financial health",
        "subtitle": f"{scope.capitalize()} statements, money in {display.unit_label}",
    }

    def fill(match: re.Match[str]) -> str:
        kind, key = match.groups()
        if kind == "narrative" and key in titles(data):
            return texts.get(key, "")
        if kind == "table" and key in tables:
            return tables[key]
        if kind == "section" and key in ("categories", "quarters", "peers", "analyses", "extra"):
            return blocks.get(key, "")
        if key is None and kind in fields:
            return fields[kind]
        raise template.failed(f"{template.path} has an unknown placeholder {match.group()}")

    qmd = PLACEHOLDER.sub(fill, strip_comments(template.text))
    return Built(qmd, texts, references, data, data_hash(data), charts)


def _collect(
    root: Path, company: str, scope: str, narrative: str | None, peers: list[str] | None = None
) -> dict[str, Any]:
    """The health report's data, with the narrative's references. E001 without the company's
    database."""
    db = company_db_path(root, company)
    if not db.is_file():
        raise DependencyMissing(no_company_message(company))
    ensure_database(db, "company")
    return collect(root, company, scope, peers, references(narrative or ""))


HEALTH = Kind(
    name="health",
    option="",
    label="health",
    skill="/report",
    example="{{metric:ebitda_margin:FY25}}",
    collect=_collect,
    stub=lambda _, company, scope, data: stub(company, scope, data),
    build=lambda _, *given: build(*given),
    lint=lint,
    gated=False,
    narrative_file="narrative.md",
    data_file="report_data.json",
)

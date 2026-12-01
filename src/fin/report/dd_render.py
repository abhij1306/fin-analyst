"""`fin report <company> --diligence`: the diligence report, one `Kind` of `fin.report.kinds` (stub,
lint, references (E874), render, audit row), for the latest engagement
(templates/report/diligence.qmd). Its `stub` and `build` also make the FDD report
(`fin.report.fdd_render`).

Files, in `reports/<company>/<scope>/` of the data folder:
- `diligence_narrative.md`: written as a stub on the first run; Claude fills it with `/diligence`.
- `diligence.html`, `diligence.docx`, `diligence.pdf`: the report.
- `diligence_data.json`: every value the report used, the narrative references with their values,
  the
  gate states it was rendered with, and the data hash.

The narrative never types a number: `{{figure:<name>:<period>}}` (e.g.
`{{figure:adjusted_ebitda:FY25}}`)
is replaced with the value from the company database. Describe, don't judge.
"""

import re
from typing import Any

from fin.audit.errors import (
    FigureReferenceUnknown,
)
from fin.config import Display
from fin.display import money
from fin.report import dd_tables as t
from fin.report.data import data_hash
from fin.report.dd_data import FIGURES, collect
from fin.report.kinds import PLACEHOLDER, Built, Kind
from fin.report.lint import FIGURE, FIGURE_EXAMPLE, lint, split_with_extras, strip_comments
from fin.report.sections import (
    Template,
    check_extras,
    extra_block,
    shipped_template,
)
from fin.report.tables import metric_text

SECTIONS = {
    "basis": "Basis and gates",
    "summary": "Summary",
    "ebitda": "Adjusted EBITDA",
    "revenue": "Revenue: core and project revenue",
    "cash": "EBITDA to cash",
    "nwc": "Working capital",
    "recon": "Reconciliations and queries",
    "collections": "Collections and ageing",
    "stub": "Stub: unaudited management accounts",
}


RULES = """- Describe, don't judge: no recommendations, ratings, or buy/sell language. Say what an
  item is and its evidence; the stub is unaudited management accounts; proposed adjustments are
  not applied."""


def stub(kind: Kind, company: str, scope: str, data: dict[str, Any]) -> str:
    """The narrative stub: instructions in an HTML comment, then one heading per section."""
    headings = "\n\n".join(f"## {title}\n" for title in kind.sections.values())
    names = ", ".join(sorted(kind.figures))
    periods = ", ".join(data["periods_shown"])
    return f"""<!--
Narrative for the {company} ({scope}) {kind.name} report. Write a few sentences under each
heading,
then run `uv run fin report {company} {kind.option}` to render. The report already has the tables;
the narrative
describes what they show.

Rules (checked before rendering):
{kind.rules}
- Never type a number. Write a reference and the renderer fills in the value:
    {{{{figure:<name>:<period>}}}}   e.g. {{{{figure:adjusted_ebitda:FY25}}}}
  Any other digit, including list numbers, stops the render with E602. Use bullet lists.
- Keep the headings as they are. Use ### for sub-headings. Names are tokens (CUST-0001), never
  real names.
- A section of your own: add a heading `## <Title>` (no digits) with its text; it renders after
  the fixed sections and is checked like the rest.
- This comment is not rendered.

Periods: {periods} (the stub is written as it is here; only revenue split, working capital and the
recast have stub or no-audit figures).
Figures: {names}
-->

{headings}"""


def _text(name: str, value: Any, display: Display, figures: dict[str, Any]) -> str:
    return (
        metric_text("ratio", value, display)
        if figures[name][1] == "ratio"
        else money(value, display)
    )


def substitute(
    text: str, data: dict[str, Any], display: Display, figures: dict[str, Any] = FIGURES
) -> tuple[str, dict[str, str]]:
    """Replace every figure reference with its value, followed by the words `data["figure_notes"]`
    gives it (a net working capital without a component says which, DI-6). E874 for an unknown
    figure or a period that is not the engagement's; a value that is missing becomes "n/a"."""
    values: dict[str, str] = {}
    problems: list[str] = []
    allowed = set(data["periods_shown"])
    for number, line in enumerate(text.splitlines(), start=1):
        for match in FIGURE.finditer(line):
            _, name, period = match.groups()
            if name not in figures:
                problems.append(f"line {number}: {match.group()}: no figure {name}")
            elif period not in allowed:
                problems.append(
                    f"line {number}: {match.group()}: {period} is not in the engagement"
                )
            else:
                value = data["figures"][name].get(period)
                note = data.get("figure_notes", {}).get(name, {}).get(period)
                shown = _text(name, value, display, figures)
                values[match.group()] = f"{shown} ({note})" if note and value is not None else shown
    if problems:
        raise FigureReferenceUnknown(
            "the narrative has references that cannot be filled:\n"
            + "\n".join(f"  {p}" for p in problems)
        )
    return FIGURE.sub(lambda m: values[m.group()], text), values


def diligence_parts(data: dict[str, Any], u: Display) -> tuple[dict[str, str], dict[str, str]]:
    """The diligence report's tables and sections, by placeholder name."""
    tables = {
        "basis": t.basis_text(data),
        "gates": t.gates_table(data),
        "ebitda": t.ebitda_table(data, u),
        "bridge": t.bridge_table(data, u),
        "adjustments": t.adjustments_table(data, u),
        "other_income": t.other_income_table(data, u),
        "revenue": t.revenue_table(data, u),
        "walk": t.walk_table(data, u),
        "nwc_year_end": t.nwc_year_end_table(data, u),
        "nwc_monthly": t.nwc_monthly_table(data, u),
        "nwc_excluded": t.nwc_excluded_table(data),
        "recon": t.recon_table(data),
        "queries": t.queries_table(data, u),
        "collections": t.collections_table(data, u),
        "collections_customers": t.collections_customers_table(data, u),
        "stub": t.stub_table(data, u),
        "findings": t.findings_table(data),
        "mappings": t.mappings_text(data),
        "sources": t.sources_appendix(data, u),
    }
    sections = {"analyses": t.analyses_block(data, u), "recast": t.recast_section(data, u)}
    return tables, sections


def build(
    kind: Kind,
    company: str,
    scope: str,
    display: Display,
    narrative: str,
    data: dict[str, Any],
    template: Template | None = None,
) -> Built:
    """Fill `template` (the kind's shipped one when None) with the data and the (already linted)
    narrative; a heading that is no section is the narrative's own and renders after the fixed
    ones. E605 when the data folder's template has a placeholder fin does not fill or no place for
    the narrative's own sections."""
    template = template or shipped_template(kind.name)
    filled, refs = substitute(strip_comments(narrative), data, display, kind.figures)
    texts, extras = split_with_extras(filled, kind.sections)
    check_extras(template, extras)
    tables, sections = kind.parts(data, display)
    sections = sections | {"extra": extra_block(extras)}
    fields = {
        "title": f"{company}: {kind.label} report",
        "subtitle": f"{scope.capitalize()} statements, money in {display.unit_label}",
    }

    def fill(match: re.Match[str]) -> str:
        place, key = match.groups()
        if place == "narrative" and key in kind.sections:
            return texts.get(key, "")
        if place == "table" and key in tables:
            return tables[key]
        if place == "section" and key in sections:
            return sections[key]
        if key is None and place in fields:
            return fields[place]
        raise template.failed(f"{template.path} has an unknown placeholder {match.group()}")

    qmd = PLACEHOLDER.sub(fill, strip_comments(template.text))
    return Built(qmd, texts, refs, data, data_hash(data), {})


DILIGENCE = Kind(
    name="diligence",
    option="--diligence",
    label="diligence",
    skill="/diligence",
    example="{{figure:adjusted_ebitda:FY25}}",
    collect=lambda root, company, scope, _: collect(root, company, scope),
    stub=stub,
    build=build,
    lint=lambda text, name: lint(text, name, FIGURE, FIGURE_EXAMPLE),
    sections=SECTIONS,
    figures=FIGURES,
    rules=RULES,
    parts=diligence_parts,
)

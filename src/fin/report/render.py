"""`fin report <company>`: narrative stub -> lint (E602) -> render HTML, docx and PDF -> audit row.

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

Rendering happens in a temporary folder next to them. Only when Quarto has produced all three files
are they moved into place, so a failed render (E601) keeps the last good report.
"""

import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from fin import installhint, systools
from fin.audit.errors import DataFolderNotWritable, DependencyMissing, ReportRenderFailed
from fin.audit.logger import Run
from fin.config import Display, load_config
from fin.db.conn import no_company_message
from fin.db.schema import ensure_database
from fin.display import convert
from fin.paths import company_db_path
from fin.report.chart import line_chart
from fin.report.customers import customers_section
from fin.report.data import CHARTS, collect, data_hash, fact_row, to_json
from fin.report.lint import REFERENCE, lint, references, split_with_extras, strip_comments
from fin.report.sections import (
    SHIPPED,
    Template,
    category_rows,
    check_extras,
    extra_block,
    load_template,
    outline,
    render_checked,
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

QMD_FILE = "health.qmd"
OUTPUTS = ("health.html", "health.docx", "health.pdf")
DATA_FILE = "report_data.json"
PLACEHOLDER = re.compile(r"\{\{(\w+)(?::(\w+))?\}\}")
QUARTO_TIMEOUT = 600


def report_dir(root: Path, company: str, scope: str) -> Path:
    return root / "reports" / company / scope


@dataclass(frozen=True)
class Built:
    qmd: str
    narrative: dict[str, str]
    references: dict[str, str]
    data: dict[str, Any]
    data_hash: str
    charts: dict[str, str]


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
    if data.get("customers"):
        blocks["customers"] = customers_section(data, display)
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
        if kind == "section" and key in ("categories", "quarters", "peers", "customers", "extra"):
            return blocks.get(key, "")
        if key is None and kind in fields:
            return fields[kind]
        raise template.failed(f"{template.path} has an unknown placeholder {match.group()}")

    qmd = PLACEHOLDER.sub(fill, strip_comments(template.text))
    return Built(qmd, texts, references, data, data_hash(data), charts)


def quarto_render(qmd: Path, outputs: tuple[str, ...] = OUTPUTS) -> None:
    """Render `qmd` to every format in its front matter, next to it. Raises E001 without Quarto
    and E601 when the render fails."""
    quarto = systools.which("quarto")
    if quarto is None:
        raise DependencyMissing(installhint.quarto_missing())
    try:
        result = subprocess.run(
            [quarto, "render", qmd.name, "--to", "all"],
            cwd=qmd.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=QUARTO_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReportRenderFailed(f"quarto render took over {QUARTO_TIMEOUT}s") from exc
    if result.returncode != 0:
        tail = "\n".join((result.stderr or result.stdout).strip().splitlines()[-20:])
        raise ReportRenderFailed(f"quarto render exited with {result.returncode}:\n{tail}")
    missing = [name for name in outputs if not (qmd.parent / name).is_file()]
    if missing:
        raise ReportRenderFailed(f"quarto render did not produce {', '.join(missing)}")


def _render_files(
    folder: Path,
    temp_name: str,
    built: Built,
    report_data: str,
    qmd_file: str = QMD_FILE,
    names: tuple[str, ...] = OUTPUTS,
    data_file: str = DATA_FILE,
) -> list[str]:
    """Render in `folder/temp_name`, then move the outputs and `report_data` into `folder`; the
    temporary folder is removed either way. Raises E003 when a file cannot be written, moved or
    removed, and E001 or E601 from Quarto."""
    temp = folder / temp_name
    outputs = []
    try:
        try:
            temp.mkdir(parents=True)
            (temp / qmd_file).write_text(built.qmd, encoding="utf-8")
            for name, svg in built.charts.items():
                (temp / name).write_text(svg, encoding="utf-8")
            (temp / data_file).write_text(report_data, encoding="utf-8")
        except OSError as exc:
            raise DataFolderNotWritable(f"cannot write the report files in {temp}: {exc}") from exc
        quarto_render(temp / qmd_file, names)
        for name in (*names, data_file):
            try:
                (temp / name).replace(folder / name)
            except OSError as exc:
                raise DataFolderNotWritable(f"cannot move {name} into {folder}: {exc}") from exc
            outputs.append(str(folder / name))
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    try:
        shutil.rmtree(temp)
    except OSError as exc:
        raise DataFolderNotWritable(f"cannot remove {temp}: {exc}") from exc
    return outputs


def make_report(
    run: Run,
    company: str,
    scope: str | None,
    render_only: bool,
    peers: list[str] | None = None,
) -> dict[str, Any]:
    """Write the narrative stub if there is none; otherwise lint, render and record the report."""
    root = run.root
    config = load_config(root)
    scope = scope or config.default_scope
    db = company_db_path(root, company)
    if not db.is_file():
        raise DependencyMissing(no_company_message(company))
    ensure_database(db, "company")
    folder = report_dir(root, company, scope)
    narrative_path = folder / "narrative.md"
    narrative = None
    if narrative_path.is_file():
        try:
            narrative = narrative_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ReportRenderFailed(f"cannot read {narrative_path}: {exc}") from exc
    data = collect(root, company, scope, peers, references(narrative or ""))

    if narrative is None:
        if render_only:
            raise ReportRenderFailed(
                f"{narrative_path} does not exist; run `uv run fin report {company}` to write the "
                "stub, then fill it with /report"
            )
        try:
            folder.mkdir(parents=True, exist_ok=True)
            narrative_path.write_text(stub(company, scope, data), encoding="utf-8")
        except OSError as exc:
            raise DataFolderNotWritable(f"cannot write {narrative_path}: {exc}") from exc
        run.event("report", f"wrote narrative stub {narrative_path}", file=str(narrative_path))
        return {
            "company": company,
            "scope": scope,
            "status": "stub_written",
            "narrative_path": str(narrative_path),
            "next": (
                "Fill in each section of the narrative (run /report in Claude Code), then run "
                f"`uv run fin report {company}` again to render. Numbers only as references, "
                "e.g. {{metric:ebitda_margin:FY25}}."
            ),
        }

    lint(narrative, str(narrative_path))
    display = config.display_for(company)
    template = load_template(root, "health")
    built = build(company, scope, display, narrative, data, template)
    report_data = {
        "company": company,
        "scope": scope,
        "display": asdict(display),
        "data_hash": built.data_hash,
        "template": template.shown(),
        "references": built.references,
        "data": built.data,
    }
    outputs = render_checked(
        template,
        lambda: _render_files(folder, f".render-{run.run_id}", built, to_json(report_data) + "\n"),
    )

    run.record(
        "reports",
        {
            "company": company,
            "output_paths": to_json(outputs),
            "template_commit": template.record(),
            "data_hash": built.data_hash,
            "narrative_path": str(narrative_path),
        },
    )
    run.event("report", f"rendered {company} ({scope}) report", context={"outputs": outputs})
    return {
        "company": company,
        "scope": scope,
        "status": "rendered",
        "outputs": outputs,
        "data_hash": built.data_hash,
        "template": template.shown(),
        "narrative_path": str(narrative_path),
        "missing_values": sorted(ref for ref, text in built.references.items() if text == "n/a"),
    }

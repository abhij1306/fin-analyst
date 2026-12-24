"""The findings document as Markdown, from the data `fin.report.make.collect` read: what matters
first (summary, findings, adjusted EBITDA, net debt, key figures, open queries and gates), then
short tables, then what the figures rest on.

One list, `_sections`, says what is in it and in which order: the sections of a diligence engagement
(`data["engagement"]`), of the financial statements (`data["statements"]`), or both. A section is
its title (`fin.report.sections.FIXED`, or a metric section's), the narrative Claude wrote under
that title, and its tables. A long table shows its largest rows and says where every row is
(`fin.report.tables.largest`). Python only formats: every figure was computed in SQL.
"""

from dataclasses import dataclass
from typing import Any

from fin.audit.errors import FigureReferenceUnknown, ReportRenderFailed
from fin.config import Display
from fin.display import money
from fin.report import dd_tables as t
from fin.report import fdd_tables as f
from fin.report import forensic_section, qoe_checks_section
from fin.report.analyses_section import analyses_section
from fin.report.data import fact_row
from fin.report.dd_data import FIGURES
from fin.report.fdd_data import FDD_FIGURES
from fin.report.lint import FIGURE, REFERENCE, split_sections, strip_comments
from fin.report.sections import FIXED, SHIPPED, category_rows
from fin.report.tables import (
    coverage_tables,
    fact_text,
    facts_table,
    findings_table,
    metric_text,
    metric_value_text,
    peers_table,
    quarters_table,
    statements_tables,
    summary_tables,
    trend_table,
)

ALL_FIGURES = {**FIGURES, **FDD_FIGURES}
Data = dict[str, Any]

INTRO = (
    "Describes the company's figures. A finding may carry a severity, its implication and a deal "
    "consideration; there is no valuation, no rating of the company as an investment and no view "
    "on whether to buy it. Names are tokens. A figure that is not confirmed has its evidence class "
    "beside it (management, inference or open)."
)
SCOPE = (
    "fin computed the figures from the documents loaded and recorded Claude's readings of "
    "contracts, notes and notices with their file and page; the readings are not verified by fin. "
    "Not done: an actuarial valuation (gratuity is indicative and undiscounted), leave encashment, "
    "a legal review of contracts or litigation, site visits, and the reconciliation of MIS or KPIs "
    "(raised as inquiries only)."
)


@dataclass(frozen=True)
class Section:
    """One section: its title, its text under the narrative, and the metrics its table shows (for
    the narrative stub)."""

    title: str
    text: str
    metrics: tuple[str, ...] = ()


def _join(*parts: str) -> str:
    """Blocks separated by blank lines; empty ones are left out."""
    return "\n\n".join(part for part in parts if part)


def _sub(title: str, text: str) -> str:
    return f"### {title}\n\n{text}"


def _findings(data: Data, u: Display) -> str:
    engagement, statements = data["engagement"], data["statements"]
    rows = (engagement or statements)["findings"]
    documents = (
        "Figures in the filed documents that do not agree. Accepted ones are in the figures as "
        "filed; open ones wait for a decision, and a held document's figures are left out.\n\n"
        + findings_table(rows, u)
    )
    if engagement is None:
        return documents
    return _join(
        f.key_findings(engagement, u),
        forensic_section.headline(engagement["forensic"]),
        _sub("Differences in the documents", documents),
    )


def _before_metrics(data: Data, u: Display) -> list[Section]:
    """What matters first."""
    e, s = data["engagement"], data["statements"]
    out = [
        Section(FIXED["summary"], f.draft_note(e) if e else ""),
        Section(FIXED["findings"], _findings(data, u)),
    ]
    if e:
        ebitda = _join(
            t.ebitda_table(e, u),
            _sub("Bridge from reported to adjusted EBITDA", t.bridge_table(e, u)),
            _sub(
                "Adjustments and their evidence",
                "Only accepted adjustments are in adjusted EBITDA; proposed ones are not applied."
                "\n\n" + t.adjustments_table(e, u),
            ),
            _sub("EBITDA to cash", t.walk_table(e, u)),
            _sub("Quality of earnings checks", qoe_checks_section.section(e, u)),
            _sub("Other income", t.other_income_table(e, u)),
        )
        debt = (
            "Net debt = debt + debt-like less cash, from the trial balance ledgers' classes and "
            "the accepted debt-like items; proposed items are not applied.\n\n"
            + f.net_debt_table(e, u)
        )
        out += [Section(FIXED["ebitda"], ebitda), Section(FIXED["net_debt"], debt)]
    if s:
        out.append(Section(FIXED["key_figures"], summary_tables(s, u)))
    if e:
        out.append(
            Section(
                FIXED["queries"],
                _join(t.queries_table(e, u), _sub("Gates", t.gates_table(e))),
            )
        )
    return out


def _of_statements(s: Data, u: Display) -> list[Section]:
    """A trend table per metric category, the latest quarters and the peers."""
    years = s["years"][-s["shown"]["years"] :]
    out = []
    for key, title in s["section_titles"].items():
        if rows := category_rows(s, key):
            metrics = tuple(name for kind, name in rows if kind == "metric")
            out.append(Section(title, trend_table(s, rows, years, u), metrics))
    if s["quarters"]:
        text = (
            "Growth is on the same quarter a year before unless it says the previous quarter; last "
            "four quarters (TTM) need four consecutive quarters.\n\n" + quarters_table(s, u)
        )
        out.append(Section(FIXED["quarters"], text))
    if s["peers"]:
        out.append(Section(FIXED["peers"], peers_table(s, u)))
    return out


def _of_engagement(e: Data, u: Display) -> list[Section]:
    """The areas of a diligence engagement."""
    revenue = _join(
        "Pass-through revenue is shown as project revenue. Growth is on core revenue only.",
        t.revenue_table(e, u),
        _sub("Contracts of the top customers and vendors", f.coverage_table(e, u)),
        _sub("Revenue visibility for the next year", f.visibility_table(e, u)),
        t.recast_section(e, u),
    )
    working_capital = _join(
        "From the trial balances through the confirmed ledger mappings.",
        t.nwc_year_end_table(e, u),
        _sub(
            "By month",
            "From the Ledger Vouchers, for ledgers whose movements tie to the trial balance. A "
            "month with ledgers left out is not the complete working capital.\n\n"
            + t.nwc_monthly_table(e, u),
        ),
        t.nwc_excluded_table(e),
    )
    collections = _join(
        "Invoiced and received are before GST; on account is what customers paid that matches no "
        "invoice. Open, with GST, is each customer's trial balance balance on its newest unpaid "
        "invoices, or, with no customer ledgers, the invoices less bank receipts, the oldest "
        "first.",
        t.collections_table(e, u),
        t.collections_customers_table(e, u) if e["collections_by_customer"] else "",
        _sub("Ageing and the doubtful debts provision", f.receivables_table(e, u)),
    )
    tax = _join(
        f.tax_table(e, u),
        _sub("GST returns as filed", f.gst_returns_table(e, u)),
        _sub("GST reconciliations", f.gst_table(e, u)),
    )
    recon = _join(t.recon_table(e), _sub("Walkthroughs", f.walkthroughs_table(e, u)))
    texts = {
        "revenue": revenue,
        "nwc": working_capital,
        "collections": collections,
        "provisions": _sub("Gratuity (indicative)", f.gratuity_table(e, u)),
        "tax": tax,
        "contingencies": f.contingencies_table(e, u),
        "related": f.related_table(e, u),
        "inquiries": f.inquiries_table(e),
        "forensic": forensic_section.section(e, u),
        "recon": recon,
        "stub": t.stub_table(e, u) if e["stub"] else "",
        "analyses": analyses_section(e["analyses"], u),
    }
    return [Section(FIXED[key], text) for key, text in texts.items() if text]


def _coverage(data: Data) -> str:
    e, s = data["engagement"], data["statements"]
    parts = [t.mappings_text(e)] if e else []
    if s:
        titles = {
            "coverage": "Mapped figures",
            "stated": "Figures the user stated",
            "corrected": "Figures corrected",
            "unread": "Pages not read",
            "unconfirmed": "Unconfirmed mappings",
            "missing": "Missing data",
        }
        found = coverage_tables(s)
        parts += [_sub(title, found[key]) for key, title in titles.items()]
    return _join(*parts)


def _sections(data: Data, u: Display) -> list[Section]:
    """Every section of this company's document, in order."""
    e, s = data["engagement"], data["statements"]
    out = _before_metrics(data, u)
    out += _of_statements(s, u) if s else []
    out += _of_engagement(e, u) if e else []
    out.append(Section(FIXED["coverage"], _coverage(data)))
    if e:
        out.append(Section(FIXED["basis"], _join(t.basis_text(e), SCOPE)))
    return out


def _appendix(data: Data, u: Display) -> str:
    """The condensed statements and where the figures come from."""
    e, s = data["engagement"], data["statements"]
    parts = []
    if s:
        parts += [
            "## Appendix: standard statements",
            "The printed subtotals of each statement; `fin statements` has every line.",
            statements_tables(s, u),
        ]
    parts.append("## Appendix: sources of the figures")
    if s:
        text = (
            "Each figure with the file and the cell or page it was read from: those the narrative "
            "cites first, then those behind the key figures, EBITDA and cash, then the rest, the "
            "latest year first. A value printed on several "
            "lines is their sum and lists each line.\n\n" + facts_table(s["appendix"], u)
        )
        parts += [_sub("Statement figures", text)]
    if e:
        parts.append(t.sources_appendix(e, u))
    if s:
        parts.append(
            f"Rules used (`fin playbook list`): {'; '.join(s['rules'])}. What each metric means: "
            "`fin sql`, metric_definitions."
        )
    return _join(*parts)


def _reference_value(data: Data, kind: str, name: str, period: str, u: Display) -> tuple[str, str]:
    """(the value as text, "") of a narrative reference, or ("", what is wrong with it)."""
    s, e = data["statements"], data["engagement"]
    if kind == "figure":
        if name not in ALL_FIGURES:
            return "", f"no figure {name}"
        if e is None or period not in e["periods_shown"]:
            return "", f"{period} is not in the engagement"
        value = e["figures"][name].get(period)
        ratio = ALL_FIGURES[name][1] == "ratio"
        shown = metric_text("ratio", value, u) if ratio else money(value, u)
        note = e["figure_notes"].get(name, {}).get(period)
        return (f"{shown} ({note})" if note else shown), ""
    if s is None or period not in s["periods"]:
        return "", f"no {period} data"
    if kind == "metric":
        if name not in s["metrics"]:
            return "", f"no metric {name}"
        return metric_value_text(s, name, s["metrics"][name].get(period), u), ""
    if name not in {row["account"] for row in s["facts"]}:
        return "", f"no account {name}"
    return fact_text(fact_row(s, name, period), u), ""


def substitute(text: str, data: Data, u: Display) -> tuple[str, dict[str, str]]:
    """`text` with every reference replaced by its value, and each reference's value; one that is
    missing (a NULL metric, no fact that period) is "n/a". A figure says beside it what it lacks
    or its evidence class (`figure_notes`). E601 for an unknown metric, account or period, E874
    for an unknown figure or a period that is not the engagement's."""
    values: dict[str, str] = {}
    unknown: dict[type[FigureReferenceUnknown | ReportRenderFailed], list[str]] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        for match in (*REFERENCE.finditer(line), *FIGURE.finditer(line)):
            kind, name, period = match.groups()
            value, problem = _reference_value(data, kind, name, period, u)
            values[match.group()] = value
            if problem:
                error = FigureReferenceUnknown if kind == "figure" else ReportRenderFailed
                unknown.setdefault(error, []).append(f"  line {number}: {match.group()}: {problem}")
    for error, problems in unknown.items():
        raise error("the narrative has references that cannot be filled:\n" + "\n".join(problems))
    for pattern in (REFERENCE, FIGURE):
        text = pattern.sub(lambda match: values[match.group()], text)
    return text, values


def _placed(
    narrative: str, sections: list[Section], data: Data
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """The narrative's text by section title, and its own sections (a heading that is no section's).
    E601 when a section this document does not have has text."""
    s = data["statements"]
    present = {section.title.lower() for section in sections}
    known = {title.lower() for title in (*FIXED.values(), *SHIPPED.values())}
    known |= {title.lower() for title in s["section_titles"].values()} if s else set()
    texts, own, absent = {}, [], []
    for title, text in split_sections(narrative):
        if title.lower() in present:
            texts[title.lower()] = text
        elif title.lower() not in known:
            own.append((title, text))
        elif text:
            absent.append(repr(title))
    if absent:
        raise ReportRenderFailed(
            f"the narrative has text under {', '.join(absent)}, which this report does not have "
            "(no data for it, or no --peers); remove it or add what it needs"
        )
    return texts, own


def build(
    company: str, scope: str, u: Display, narrative: str, data: Data
) -> tuple[str, dict[str, str]]:
    """The document's Markdown and the value of each narrative reference. `narrative` is already
    linted (`fin.report.lint.lint`)."""
    filled, values = substitute(strip_comments(narrative), data, u)
    sections = _sections(data, u)
    texts, own = _placed(filled, sections, data)
    parts = [
        f"# {company}: findings",
        f"{scope.capitalize()} statements, money in {u.unit_label}. {INTRO}",
    ]
    for section in sections:
        text = texts.get(section.title.lower(), "")
        if section.title == FIXED["summary"] and not text:
            text = "No narrative yet (`/report` writes it)."
        parts += [f"## {section.title}", text, section.text]
    parts += [_join(f"## {title}", text) for title, text in own if text]
    return _join(*parts, _appendix(data, u)) + "\n", values


def stub(company: str, scope: str, u: Display, data: Data) -> str:
    """The narrative stub: instructions in an HTML comment, then one heading per section, a metric
    section's with what its metrics mean."""
    s, e = data["statements"], data["engagement"]
    lines = []
    if s:
        lines += [
            "References to the statements' figures, {{metric:<metric>:<period>}} and "
            "{{fact:<account>:<period>}}:",
            f"  Periods: {', '.join(s['periods'])}",
            f"  Metrics: {', '.join(sorted(s['metrics']))}",
            f"  Accounts: {', '.join(sorted({row['account'] for row in s['facts']}))}",
        ]
    if e:
        lines += [
            "References to the engagement's figures, {{figure:<name>:<period>}}:",
            f"  Periods: {', '.join(e['periods_shown'])}",
            f"  Figures: {', '.join(sorted(ALL_FIGURES))}",
        ]
    named = "\n".join(lines)
    headings = "\n\n".join(
        f"## {section.title}\n{_meanings(section, s)}" for section in _sections(data, u)
    )
    return f"""<!--
Narrative for the {company} ({scope}) findings document. report.md, next to this file, already has
every table: read it, write a few sentences under each heading that needs them, then run
`uv run fin report {company}` again.

Rules (checked before anything is written):
- Describe what the figures show: no recommendation, no valuation, no rating of the company, no buy
  or don't-buy language (E972). A finding may have a severity, an implication and a deal
  consideration. A forensic flag is an entry for the company to explain, never a conclusion.
- Never type a number. Write a reference, e.g. {{{{metric:ebitda_margin:FY25}}}},
  {{{{fact:revenue:FY25}}}} or {{{{figure:adjusted_ebitda:FY25}}}}; fin fills in the value. Any
  other digit, list numbers included, stops the report (E602). Periods (FY25) and tokens
  (CUST-0001) are plain text. Use bullet lists.
- Proposed adjustments and items are not applied; the stub is unaudited management accounts.
- Keep the headings as they are; one with nothing to say stays empty. Use ### below them. A section
  of your own is a new `## <Title>` (no digits); it comes after the fixed sections.
- This comment is not in the document.

{named}
-->

{headings}"""


def _meanings(section: Section, statements: Data | None) -> str:
    if not section.metrics or statements is None:
        return ""
    info = statements["metric_info"]
    listed = "\n".join(
        f"- {info[m]['label']} ({m}): {info[m]['definition']}" for m in section.metrics
    )
    return f"<!-- What this section's table shows:\n{listed.replace('--', '- -')}\n-->\n"

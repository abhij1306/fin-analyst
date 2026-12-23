"""Display formatting and the report's Markdown tables, from the data `fin.report.data.collect`
read. Python only formats here: every value was computed in SQL.

A metric's display name (`label`), unit, whether a ratio shows as times (`times`) and its order come
from `metric_definitions`: `data["metric_info"]` has every metric (the other scope's and peers'
included), `data["definitions"]` the ones this scope has, in report order.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fin.audit.errors import UnexpectedError
from fin.config import Display
from fin.display import money
from fin.output import escape
from fin.report.data import value_of
from fin.statements import STATEMENTS
from fin.statements import TITLES as STATEMENT_TITLES

FACT_LABELS = {"revenue": "Revenue", "pat": "Profit after tax"}


def metric_text(
    unit: str,
    value: Decimal | None,
    display: Display | None,
    times: bool = False,
    measure: str | None = None,
) -> str:
    """A metric value for display: money in `display` (needed for money only), days, a count, a
    quantity in its unit of measure ("1,200 tonnes"), rupees per unit ("₹4,100.00 per tonnes"), a
    ratio as times ("2.35x") when `times`, else as a percentage. `measure` is the unit of
    measure of the operating figures a quantity or per-unit metric reads (SURFACE-14)."""
    if value is None:
        return "n/a"
    if unit == "rupees":
        if display is None:
            raise UnexpectedError("money needs the display settings")
        return money(value, display)
    if unit == "rupees_per_share":
        return f"₹{value.quantize(Decimal('0.01'), ROUND_HALF_UP)}"
    if unit == "days":
        return f"{value.quantize(Decimal('0.1'), ROUND_HALF_UP)} days"
    plain = f"{value.quantize(Decimal('0.01'), ROUND_HALF_UP).normalize():f}"
    if unit == "quantity" and measure:
        return f"{plain} {measure}"
    if unit == "per_unit" and measure:
        return f"₹{value.quantize(Decimal('0.01'), ROUND_HALF_UP)} per {measure}"
    if unit in ("count", "quantity", "per_unit"):
        return plain
    if times:
        return f"{value.quantize(Decimal('0.01'), ROUND_HALF_UP)}x"
    return f"{(value * 100).quantize(Decimal('0.1'), ROUND_HALF_UP)}%"


def fact_text(row: dict[str, Any] | None, display: Display) -> str:
    """A fact (a `data["facts"]` row) for display in its account's unit: money in `display`,
    earnings per share in rupees as printed."""
    return "n/a" if row is None else metric_text(row["unit"], row["value"], display)


def _definition(data: dict[str, Any], metric: str) -> dict[str, Any]:
    return data["metric_info"][metric]


def label(data: dict[str, Any], metric: str) -> str:
    return _definition(data, metric)["label"]


def is_times(data: dict[str, Any], metric: str) -> bool:
    return _definition(data, metric)["times"]


def metric_value_text(
    data: dict[str, Any], metric: str, value: Decimal | None, display: Display
) -> str:
    """A value of `metric` for display, in the metric's unit."""
    found = _definition(data, metric)
    return metric_text(
        found["unit"], value, display, is_times(data, metric), found.get("unit_of_measure")
    )


def _row_label(data: dict[str, Any], kind: str, name: str) -> str:
    """A metric's label; a fact's from FACT_LABELS, else its account name in words (a summary row
    the rule report_key_metrics names, R81)."""
    if kind == "fact":
        return FACT_LABELS.get(name) or name.replace("_", " ").capitalize()
    return label(data, name)


def _value_text(
    data: dict[str, Any], kind: str, name: str, value: Decimal | None, display: Display
) -> str:
    """A row's value for display: a fact in its account's unit, a metric in the metric's."""
    if kind == "fact":
        return metric_text(data["fact_units"][name], value, display)
    return metric_value_text(data, name, value, display)


def _cell(data: dict[str, Any], kind: str, name: str, period: str, display: Display) -> str:
    return _value_text(data, kind, name, value_of(data, kind, name, period), display)


def table(header: list[str], rows: list[list[str]], empty: str) -> str:
    """A Markdown pipe table, or `empty` (a sentence) when there are no rows. Every cell goes
    through `escape.markdown_cell`: callers pass plain text."""
    if not rows:
        return empty

    def line(cells: list[str]) -> str:
        return "| " + " | ".join(map(escape.markdown_cell, cells)) + " |"

    return "\n".join([line(header), "|" + "|".join("---" for _ in header) + "|", *map(line, rows)])


def _with_notes(
    data: dict[str, Any], shown: str, notes: Any, names: list[str], periods: list[str]
) -> str:
    """The table, then what the notes of its metrics say (a year annualised, what EBITDA holds)."""
    said = [
        f"{label(data, name)} {period}: {note}."
        for name in names
        for period, note in notes.get(name, {}).items()
        if period in periods
    ]
    return f"{shown}\n\n{' '.join(said)}" if said else shown


def trend_table(
    data: dict[str, Any], rows: list[tuple[str, str]], periods: list[str], display: Display
) -> str:
    body = [
        [_row_label(data, kind, name)] + [_cell(data, kind, name, p, display) for p in periods]
        for kind, name in rows
    ]
    metrics = [name for kind, name in rows if kind == "metric"]
    return _with_notes(data, table(["", *periods], body, ""), data["notes"], metrics, periods)


def summary_tables(data: dict[str, Any], display: Display) -> str:
    """One key-metrics table per scope the company has (both scopes where present)."""
    parts = []
    for scope, s in data["summary"].items():
        body = []
        for kind, name, values in s["rows"]:
            text = [_value_text(data, kind, name, values[y], display) for y in s["years"]]
            body.append([_row_label(data, kind, name), *text])
        shown = f"**{scope.capitalize()}**\n\n" + table(["", *s["years"]], body, "")
        metrics = [name for kind, name, _ in s["rows"] if kind == "metric"]
        parts.append(_with_notes(data, shown, s["notes"], metrics, s["years"]))
    return "\n\n".join(parts)


def quarters_table(data: dict[str, Any], display: Display) -> str:
    quarters = data["quarters"][-data["shown"]["quarters"] :]
    rows = [
        ("metric", m)
        for m in data["quarter_rows"]
        if m in data["metrics"] and any(q in data["metrics"][m] for q in quarters)
    ]
    return trend_table(data, rows, quarters, display)


def peers_table(data: dict[str, Any], display: Display) -> str:
    peers = data["peers"]
    if peers["year"] is None:
        return (
            f"No fiscal year is loaded for every company ({', '.join(peers['companies'])}) in "
            f"{data['scope']} figures, so there is no comparison."
        )
    year = peers["year"]
    values: dict[tuple[str, str], dict[str, Decimal | None]] = {}
    for company, rows in peers["rows"].items():
        for kind, name, by_year in rows:
            values.setdefault((kind, name), {})[company] = by_year[year]
    body = []
    for kind, name in data["key_rows"]:
        if (kind, name) not in values:
            continue
        cells = [
            _value_text(data, kind, name, values[(kind, name)].get(company), display)
            for company in peers["companies"]
        ]
        body.append([_row_label(data, kind, name), *cells])
    return f"Fiscal year {year}, {data['scope']}.\n\n" + table(["", *peers["companies"]], body, "")


def statements_tables(data: dict[str, Any], display: Display) -> str:
    """The condensed statements: printed subtotals only, one table per statement. A subtotal its
    mapped lines do not add up to is marked †, with a note."""
    parts = []
    years = data["years"][-data["shown"]["years"] :]
    for statement in STATEMENTS:
        lines: dict[tuple[int, str], dict[str, str]] = {}
        for r in data["statements"]:
            if r["statement"] == statement:
                text = money(r["value"], display) + ("" if r["complete"] else " †")
                lines.setdefault((r["line_no"], r["label"]), {})[r["period"]] = text
        if not lines:
            continue
        body = [
            [name, *(by_year.get(y, "n/a") for y in years)]
            for (_, name), by_year in sorted(lines.items())
        ]
        title = STATEMENT_TITLES[statement]
        parts.append(f"### {title}\n\n" + table(["", *years], body, ""))
    if any(not r["complete"] for r in data["statements"]):
        parts.append(
            "† As printed; the lines under it that are mapped do not add up to it (some are not "
            "mapped, or not printed). `fin statements` shows what the lines explain."
        )
    return "\n\n".join(parts) or "No statements."


def definitions_table(data: dict[str, Any]) -> str:
    return (
        table(
            ["Category", "Metric", "Definition", "Formula"],
            [
                [
                    d["category"].replace("_", " "),
                    f"{d['label']} (`{d['metric']}`)"
                    + (", saved metric" if d.get("saved") else ""),
                    d["definition"],
                    f"`{d['formula']}`",
                ]
                for d in data["definitions"]
            ],
            "No metrics.",
        )
        + "\n\nRules used (`fin playbook list`): "
        + "; ".join(data["rules"])
        + "."
    )


def findings_table(data: dict[str, Any], display: Display) -> str:
    def with_source(value: Decimal | None, source: str | None, file: str | None = None) -> str:
        where = ", ".join(x for x in (file, source) if x)
        return money(value, display) + (f" ({where})" if where else "")

    return table(
        ["Finding", "Document", "Check", "Period", "Line", "This document", "Compared with"],
        [
            [
                row["status"],
                f"{row['file_name'] or ''} ({row['document_status']})",
                row["code"],
                row["period"] or "",
                row["label"] or "",
                with_source(row["fin_value"], row["fin_source"]),
                with_source(row["other_value"], row["other_source"], row["other_file"]),
            ]
            for row in data["findings"]
        ],
        "No open or accepted findings.",
    )


def coverage_tables(data: dict[str, Any]) -> dict[str, str]:
    coverage = table(
        [
            "Statement",
            "Figures read",
            "Mapped",
            "Mapped share",
        ],
        [
            [
                STATEMENT_TITLES[row["statement"]],
                str(row["figures"]),
                str(row["mapped"]),
                metric_text("ratio", row["mapped_share"], None),
            ]
            for row in data["coverage"]
        ],
        "No figures loaded.",
    )
    unread = table(
        ["File", "Statement", "Page or sheet", "Reason"],
        [
            [
                row["file_name"],
                row["statement"],
                _page_or_sheet(row),
                f"{row['code']} {row['reason']}",
            ]
            for row in data["unread"]
        ],
        "None: fin read every statement page of the loaded documents.",
    )
    unconfirmed = table(
        ["File", "Label", "Periods"],
        [[row["file_name"], row["raw_label"], row["years"]] for row in data["unconfirmed"]],
        "No unconfirmed mappings.",
    )
    missing = table(
        ["Scope", "Period", "Metric", "Missing inputs"],
        [
            [row["scope"], row["period"], label(data, row["metric"]), row["missing_inputs"]]
            for row in data["missing"]
        ],
        "No missing data: every metric the report shows has a value.",
    )
    return {
        "coverage": coverage,
        "stated": stated_table(data),
        "corrected": corrected_table(data),
        "unread": unread,
        "unconfirmed": unconfirmed,
        "missing": missing,
    }


def stated_table(data: dict[str, Any]) -> str:
    """The figures the user stated, in rupees as stated (rupees per share for EPS), with the
    user's reason (escaped: it is free text)."""
    return table(
        ["Account", "Period", "Value (rupees; per share for EPS)", "In use", "Reason"],
        [
            [
                f"`{row['account']}`",
                row["period"],
                f"{row['value']:,}",
                "yes" if row["in_use"] else "no: a loaded document gives it",
                row["reason"],
            ]
            for row in data["stated"]
        ],
        "None: every figure comes from a loaded document.",
    )


def corrected_table(data: dict[str, Any]) -> str:
    """The figures corrected with `fin fact correct`: where each was read, the value before and
    after (rupees, rupees per share for EPS), and the reason (escaped: it is free text)."""
    return table(
        ["Account", "Period", "Source", "Read", "Corrected (rupees; per share for EPS)", "Reason"],
        [
            [
                f"`{row['account']}`" if row["account"] else "(unmapped)",
                row["period"],
                f"{row['file_name']} {row['source']}",
                f"{row['original_value']:,}",
                f"{row['value']:,}",
                row["reason"],
            ]
            for row in data["corrected"]
        ],
        "None: no figure fin read was corrected.",
    )


def _page_or_sheet(row: dict[str, Any]) -> str:
    """Where an unread statement is: its page, or its sheet (an Excel sheet held, E204)."""
    return f"sheet {row['sheet']}" if row.get("sheet") else str(row["page"])


def facts_table(data: dict[str, Any], display: Display) -> str:
    """The appendix facts (`data["appendix"]`), each in its account's unit, with its source."""
    return table(
        ["Scope", "Account", "Period", "Value", "File", "Source"],
        [
            [
                row["scope"],
                f"`{row['account']}`",
                row["period"],
                fact_text(row, display),
                row["file_name"],
                row["source_ref"],
            ]
            for row in data["appendix"]
        ],
        "No facts.",
    )

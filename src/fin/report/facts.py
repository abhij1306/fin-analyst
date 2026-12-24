"""What `/report` writes the narrative from: each section's figures by the name that cites them, and
the first rows of its lists, short enough to print. `report.md` has every table."""

import re
from collections.abc import Callable, Sequence
from typing import Any

from fin.config import Display
from fin.output.listed import cut
from fin.report.fdd_tables import finding_amount
from fin.report.sections import FIXED

Data = dict[str, Any]
Value = Callable[[str, str, str], tuple[str, str]]

FIGURES_OF = {
    "ebitda": (
        "reported_ebitda", "accepted_adjustments", "proposed_adjustments", "adjusted_ebitda",
        "adjusted_ebitda_margin", "cfo", "capex", "free_cash_flow", "cash_conversion",
    ),
    "net_debt": ("net_debt_cash", "net_debt_debt", "net_debt_debt_like", "net_debt"),
    "revenue": (
        "sales_revenue", "core_revenue", "core_revenue_growth", "passthrough_share",
        "recast_revenue_effect",
    ),
    "nwc": ("net_working_capital", "nwc_trade_receivables", "nwc_inventories",
            "nwc_trade_payables"),
    "tax": ("effective_tax_rate",),
}  # fmt: skip
FACTS_OF = ("revenue", "pat")
RESTATED = re.compile(r" \([^()]*, finding \d+\)")
ROWS_OF = {"findings": 8, "queries": 6, "contingencies": 4, "related": 5, "coverage": 3}
"""The sections with lists worth words, and how many first rows of each table are printed."""
WIDE = 150
NOTHING = {"", "n/a", "–", "None"}
RULE = re.compile(r"\|[-:| ]+\|")


def _series(kind: str, name: str, periods: Sequence[str], value: Value, unit: str) -> str | None:
    """`kind:name` and its value per period; None when no period has one."""
    shown = [value(kind, name, period)[0].replace(f" {unit}", "") for period in periods]
    if all(text in NOTHING for text in shown):
        return None
    return f"  {kind}:{name} {' | '.join(text or 'n/a' for text in shown)}"


def _notes(
    notes: dict[str, dict[str, str]], names: Sequence[str], years: Sequence[str]
) -> list[str]:
    """What the metrics' notes say (a year annualised, growth between unlike years), each note once
    with the metrics it is of; a restatement's figures are in its finding."""
    of: dict[tuple[str, str], list[str]] = {}
    for name in names:
        for period, note in notes.get(name, {}).items():
            if period in years:
                for said in RESTATED.sub("", note).split("; "):
                    of.setdefault((period, said), []).append(name)
    return [f"  {', '.join(found)} {period}: {note}" for (period, note), found in of.items()]


def _final(rows: Sequence[Data], u: Display) -> list[str]:
    """The due diligence findings of the report, a line each, with what they say in full."""
    return [
        "  "
        + "; ".join(
            part
            for part in (
                f"finding #{r['finding_id']} ({r['severity']}, {r['status']}) {r['title']}",
                r["observation"],
                r["implication"],
                f"amount {finding_amount(r, u)}",
                str(r["deal_consideration"]).replace("_", " "),
                f"evidence {r['evidence']}",
            )
            if part
        )
        for r in rows
    ]


def _rows(text: str, limit: int) -> list[str]:
    """The first rows of each table in a section, without the empty cells."""
    out: list[str] = []
    table: list[str] = []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            table.append(line)
            continue
        body = [row for row in table[1:] if not RULE.fullmatch(row)]
        for row in body[:limit]:
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", row)[1:-1]]
            out.append("  " + cut("; ".join(c for c in cells if c not in NOTHING), WIDE))
        if len(body) > limit:
            out.append(f"  and {len(body) - limit} more")
        table = []
    return out


def lines(sections: Sequence[Any], data: Data, u: Display, value: Value) -> list[str]:
    """The facts, a block per section that has any."""
    s, e, unit = data["statements"], data["engagement"], u.unit_label
    years = s["years"][-s["shown"]["years"] :] if s else []
    engaged = e["periods_shown"] if e else []
    keys = {title: key for key, title in FIXED.items()}
    out = [
        f"Facts for the narrative. Cite a value as {{{{<kind>:<name>:<period>}}}}; {unit}.",
        *([f"fact, metric: {' | '.join(years)}"] if s else []),
        *([f"figure: {' | '.join(engaged)}"] if e else []),
    ]
    for section in sections:
        key = keys.get(section.title, "")
        found = [_series("figure", n, engaged, value, unit) for n in FIGURES_OF.get(key, ()) if e]
        if key == "key_figures":
            found += [_series("fact", name, years, value, unit) for name in FACTS_OF]
        found += [_series("metric", name, years, value, unit) for name in section.metrics]
        block = [line for line in found if line]
        block += _notes(s["notes"], section.metrics, years) if s else []
        if key == "findings" and e:
            block += _final(e["fdd_findings"], u)
        if key in ROWS_OF:
            block += _rows(section.text, ROWS_OF[key])
        if block:
            out += [section.title, *block]
    return out

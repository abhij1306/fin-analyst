"""What the report's sections are called and what its tables list (SPEC-23 row 6; docs/product.md
"Reports"), read from the data folder where a company differs.

- **Metric sections** are the categories of `metric_definitions`, in definition order. A built-in
  category has its shipped title (`SHIPPED`); a saved metric's own category has the title proposed
  with it (`saved_metrics.category_title`), else its name in words. `headline` and `ttm` are shown
  by the key figures and quarter tables, not as sections; a saved metric in one of them goes under
  "Company measures".
- **The fixed sections** (`FIXED`) are what `fin.report.document` builds; it leaves out one that
  does not apply.
- **The key figures and quarter tables** list what the rules `report_key_metrics` and
  `report_quarter_metrics` name (fin's default: the lists the report always showed), checked
  against `metric_definitions` and the accounts when used: E710 for a name that is neither.
"""

import re
from typing import Any, cast

import duckdb

from fin.audit.errors import PlaybookEntryInvalid, SavedMetricInvalid
from fin.playbook import values

SHIPPED = {
    "profitability": "Profitability",
    "returns": "Returns",
    "liquidity": "Liquidity",
    "solvency": "Solvency",
    "efficiency": "Efficiency and working capital",
    "cash_flow": "Cash flow",
    "growth": "Growth",
    "earnings_quality": "Earnings quality",
    "per_share": "Per share",
    "lender": "Lending",
    "company_measures": "Company measures",
}
OWN = "company_measures"
ELSEWHERE = ("ttm", "headline")
FIXED = {
    "summary": "Summary",
    "findings": "Findings",
    "ebitda": "Adjusted EBITDA",
    "net_debt": "Net debt and debt-like items",
    "key_figures": "Key figures",
    "queries": "Open queries and gates",
    "quarters": "Latest quarters",
    "peers": "Peer comparison",
    "revenue": "Revenue, contracts and visibility",
    "nwc": "Working capital",
    "collections": "Collections and receivables",
    "provisions": "Provisions and payroll",
    "tax": "Tax",
    "contingencies": "Contingencies and commitments",
    "related": "Related parties",
    "inquiries": "Management inquiries",
    "forensic": "Forensic tests",
    "recon": "Reconciliations and walkthroughs",
    "stub": "Stub: unaudited management accounts",
    "analyses": "Analyses",
    "coverage": "Data coverage",
    "basis": "Basis and scope",
}
RESERVED = frozenset({"summary", "quarters", "peers", "findings", "coverage", "analyses",
                      "categories", "extra"})  # fmt: skip
CATEGORY_FACTS = {"growth": ["revenue", "pat"]}
FACT = "fact:"
TITLE = re.compile(r"[A-Za-z][A-Za-z ,&'()-]{0,59}")

_OWN_TITLES_SQL = """
SELECT category, category_title FROM saved_metrics
WHERE status = 'confirmed' AND category_title IS NOT NULL ORDER BY position
"""


def words(category: str) -> str:
    """A category name as a title: `plant_output` is "Plant output"."""
    return category.replace("_", " ").capitalize()


def section_of(definition: dict[str, Any]) -> str | None:
    """The metric section a metric definition is shown in; None for a built-in `headline` or
    `ttm` metric (the key figures and quarter tables show those)."""
    category = definition["category"]
    if category in ELSEWHERE:
        return OWN if definition.get("saved") else None
    return category


def check_category(category: str, title: str | None, builtin: set[str]) -> str | None:
    """The section title a saved metric's category takes (None: its shipped title or its name in
    words). E506 for a category that is a fixed section's key, a title given for a category with a
    shipped title, a title with a digit or a fixed or shipped section's title (a heading the
    narrative lint and the section split read), or a new category with a digit and no title."""
    text = (title or "").strip()
    problem = ""
    if category in RESERVED:
        problem = f"{category} is a fixed section of the report; choose another category name"
    elif text and (category in builtin or category in SHIPPED):
        problem = f"{category} has its own title; leave the category title out"
    elif any(ch.isdigit() for ch in text or words(category)):
        problem = "a section title has no digits (the narrative lint reads headings); give one"
    elif text and not TITLE.fullmatch(text):
        problem = "a section title is letters, spaces and , - & ' ( ), up to 60 characters"
    elif text.lower() in {t.lower() for t in (*FIXED.values(), *SHIPPED.values())}:
        problem = f"{text!r} is the title of a report section already; choose another"
    if problem:
        raise SavedMetricInvalid(f"category {category}: {problem}")
    return text or None


def own_titles(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    """The section title of each saved metric's own category: the first confirmed metric's."""
    found: dict[str, str] = {}
    for category, title in con.execute(_OWN_TITLES_SQL).fetchall():
        found.setdefault(category, title)
    return found


def titles(definitions: list[dict[str, Any]], own: dict[str, str]) -> dict[str, str]:
    """{section key: title} of the metric sections of `definitions`, in their order. A title
    another section already has is followed by the category in words."""
    found: dict[str, str] = {}
    taken = {title.lower() for title in FIXED.values()}
    for definition in definitions:
        key = section_of(definition)
        if key is None or key in found:
            continue
        title = SHIPPED.get(key) or own.get(key) or words(key)
        if title.lower() in taken:
            title = f"{title} ({words(key)})"
        taken.add(title.lower())
        found[key] = title
    return found


def category_rows(data: dict[str, Any], key: str) -> list[tuple[str, str]]:
    """The facts and metrics a metric section's table shows: metrics with a value row in this
    scope's years, in metric_definitions order."""
    metrics = [
        d["metric"]
        for d in data["definitions"]
        if section_of(d) == key and any(p in data["metrics"][d["metric"]] for p in data["years"])
    ]
    facts = [("fact", a) for a in CATEGORY_FACTS.get(key, []) if metrics]
    return facts + [("metric", m) for m in metrics]


def _names(con: duckdb.DuckDBPyConnection, rule: str, accounts: set[str] | None) -> list[str]:
    """The items of a report rule, each a metric of metric_definitions or (with `accounts`)
    `fact:<account>`. E710 naming the rule and its source for an item that is neither."""
    found = values.read(con, rule)
    metrics = {row[0] for row in con.execute("SELECT metric FROM metric_definitions").fetchall()}
    items = [str(item) for item in cast(tuple[str, ...], found.value or ())]
    unknown = [
        item
        for item in items
        if not (
            item.removeprefix(FACT) in (accounts or set())
            if item.startswith(FACT)
            else item in metrics
        )
    ]
    if unknown:
        what = "a metric (metric_definitions)" + (" or fact:<account>" if accounts else "")
        raise PlaybookEntryInvalid(
            f"rule {rule} ({found.source}) names {', '.join(unknown)}, which is not {what}; "
            f"a new value is the user's decision (`fin playbook add --rule {rule} --value ...`)"
        ).with_context(rule=rule, value=",".join(unknown))
    return items


def key_rows(con: duckdb.DuckDBPyConnection, accounts: set[str]) -> list[tuple[str, str]]:
    """The key figures and peer tables' rows, (kind, name), from the rule report_key_metrics."""
    return [
        ("fact", item.removeprefix(FACT)) if item.startswith(FACT) else ("metric", item)
        for item in _names(con, "report_key_metrics", accounts)
    ]


def quarter_rows(con: duckdb.DuckDBPyConnection) -> list[str]:
    """The quarter table's metrics, from the rule report_quarter_metrics."""
    return _names(con, "report_quarter_metrics", None)

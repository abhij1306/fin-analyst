"""What a report shows, read from the data folder (SPEC-23 row 6; docs/product.md "Reports and
dashboards"). The repo ships defaults; nothing a client meets is fixed by editing it.

- **Metric sections** are the categories of `metric_definitions`, in definition order. A built-in
  category has its shipped title (`SHIPPED`); a saved metric's own category has the title proposed
  with it (`saved_metrics.category_title`), else its name in words. `headline` and `ttm` are shown
  by the summary and quarter tables, not as sections; a saved metric in one of them goes under
  "Company measures".
- **The summary and quarter tables** list what the rules `report_key_metrics` and
  `report_quarter_metrics` name (fin's default: the lists the report always showed), checked
  against `metric_definitions` and the accounts when used: E710 for a name that is neither.
- **The narrative's own sections**: a `## Title` that is no section of the report is the user's own;
  it renders after the fixed sections (`{{section:extra}}`) and is linted like the rest.
- **Templates**: `<data>/templates/report/<name>.qmd` (health, diligence, fdd) is used in place of
  the shipped one once the user confirmed it as it is (`fin.data_templates`; E606 otherwise), and
  the report records `sha256:<hex>` where the shipped template's commit goes. E605 when it cannot
  be read or does not render; the shipped one is never used in its place.
"""

import hashlib
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import duckdb

from fin.audit.errors import (
    FinError,
    PlaybookEntryInvalid,
    ReportRenderFailed,
    ReportTemplateFailed,
    SavedMetricInvalid,
)
from fin.config import load_config
from fin.data_templates import FILES, applied, shown
from fin.data_templates import REPORTS as KINDS
from fin.db.conn import connect
from fin.db.rows import remembered_dicts
from fin.paths import company_db_path
from fin.playbook import values
from fin.report.lint import DIGIT, FISCAL_YEAR, split_with_extras, strip_comments

REPO = Path(__file__).resolve().parents[3]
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
    "quarters": "Latest quarters",
    "peers": "Peer comparison",
    "findings": "Findings",
    "coverage": "Data coverage",
}
RESERVED = frozenset({*FIXED, "analyses", "categories", "extra"})
CATEGORY_FACTS = {"growth": ["revenue", "pat"]}
EXTRA = "{{section:extra}}"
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
    `ttm` metric (the summary and quarter tables show those)."""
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


def report_titles(section_titles: dict[str, str]) -> dict[str, str]:
    """Every section of the health report by key, in order: the summary, the metric sections, then
    the fixed ones."""
    return {"summary": FIXED["summary"], **section_titles} | {
        key: title for key, title in FIXED.items() if key != "summary"
    }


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


def outline(data: dict[str, Any], keys: list[str]) -> list[dict[str, Any]]:
    """Each section of `keys` with the metrics its table shows (label, name, definition)."""
    info = data["metric_info"]
    every = report_titles(data["section_titles"])
    return [
        {
            "key": key,
            "title": every[key],
            "metrics": [
                {"metric": m, "label": info[m]["label"], "definition": info[m]["definition"]}
                for kind, m in category_rows(data, key)
                if kind == "metric"
            ],
        }
        for key in keys
    ]


def extra_block(extras: list[tuple[str, str]]) -> str:
    """The narrative's own sections, each under its heading; one with no text is left out."""
    return "\n\n".join(f"## {title}\n\n{text}" for title, text in extras if text)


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
    """The summary and peer tables' rows, (kind, name), from the rule report_key_metrics."""
    return [
        ("fact", item.removeprefix(FACT)) if item.startswith(FACT) else ("metric", item)
        for item in _names(con, "report_key_metrics", accounts)
    ]


def quarter_rows(con: duckdb.DuckDBPyConnection) -> list[str]:
    """The quarter table's metrics, from the rule report_quarter_metrics."""
    return _names(con, "report_quarter_metrics", None)


@dataclass(frozen=True)
class Template:
    """The template a report is built from: the data folder's when there is one, else the
    shipped one."""

    name: str
    path: Path
    text: str
    own: bool

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def record(self) -> str | None:
        """What the report's audit row keeps for it: `sha256:<hex>` for the data folder's, the last
        commit that changed it for the shipped one (None outside a git checkout)."""
        return f"sha256:{self.sha256}" if self.own else template_commit(self.path)

    def shown(self) -> dict[str, str]:
        return {
            "report": self.name,
            "path": str(self.path),
            "from": "data folder" if self.own else "shipped",
            "sha256": self.sha256,
        }

    def failed(self, problem: str) -> ReportRenderFailed:
        """The error for a template that does not render: E605 for the data folder's (the shipped
        one is not used in its place), E601 for the shipped one."""
        if not self.own:
            return ReportRenderFailed(problem)
        return ReportTemplateFailed(
            f"the report template {self.path} does not render: {problem}\nThe shipped template is "
            "not used in its place: fix this one, or move it out of templates/report/ to use the "
            "shipped one"
        ).with_context(template=str(self.path))


def shipped_template(name: str) -> Template:
    """The template in the repo. E601 when it cannot be read."""
    path = REPO / "templates" / "report" / f"{name}.qmd"
    try:
        return Template(name, path, path.read_text(encoding="utf-8"), own=False)
    except OSError as exc:
        raise ReportRenderFailed(f"cannot read the template {path}: {exc}") from exc


def load_template(root: Path, name: str) -> Template:
    """The data folder's template of report `name` when the user confirmed it as it is
    (`fin.data_templates`), else the shipped one. E606 for a file there the user did not confirm,
    E605 when the confirmed one cannot be used."""
    path = applied(root, name)
    if path is None:
        return shipped_template(name)
    try:
        template = Template(name, path, path.read_text(encoding="utf-8"), own=True)
    except (OSError, UnicodeDecodeError) as exc:
        raise Template(name, path, "", own=True).failed(f"it cannot be read: {exc}") from exc
    if problem := own_problem(template.text):
        raise template.failed(problem)
    return template


_FILLED = re.compile(r"\{\{\w+(?::\w+)?\}\}")
_CODE = re.compile(r"(?:^\s*`{3,}\s*\{)|(?:`\{\w+\})|(?:\{\{<)", re.MULTILINE)
_RUNS = re.compile(r"^\s*(?:filters|engine|jupyter|knitr|include-[\w-]+)\s*:", re.MULTILINE)


def own_problem(text: str) -> str:
    """Why a data-folder template may not be used ('' when it may): its body types a number (every
    figure is a placeholder fin fills from the database), or it runs code or pulls in a file (a code
    cell, inline code, a shortcode, or a front-matter filter, engine or include), so the report
    shows only what fin read from its views."""
    front, body = "", text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        front, body = (text[:end], text[end + 4 :]) if end != -1 else (text, "")
    if _CODE.search(body) or _RUNS.search(front):
        return (
            "it runs code or pulls in a file (a code cell, inline code, a shortcode, or a "
            "filter, engine or include in its front matter); a report shows only fin's figures"
        )
    lines = [
        line.strip()
        for line in strip_comments(body).splitlines()
        if DIGIT.search(FISCAL_YEAR.sub("", _FILLED.sub("", line)))
    ]
    if lines:
        return f"it types a number outside a placeholder: {lines[0][:60]!r}; figures come from fin"
    return ""


def template_commit(path: Path) -> str | None:
    """The last commit that changed the shipped template at `path`, or None outside a git
    checkout."""
    git = shutil.which("git")
    if git is None or not (REPO / ".git").exists():
        return None
    result = subprocess.run(
        [git, "-C", str(REPO), "log", "-1", "--format=%H", "--", str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return (result.stdout.strip() or None) if result.returncode == 0 else None


def render_checked(template: Template, render: Callable[[], list[str]]) -> list[str]:
    """Run `render`; a render failure (E601) with the data folder's template is E605, naming it."""
    try:
        return render()
    except ReportTemplateFailed:
        raise
    except ReportRenderFailed as exc:
        if template.own:
            raise template.failed(exc.message) from exc
        raise


def check_extras(template: Template, extras: list[tuple[str, str]]) -> None:
    """E605 when the narrative has sections of its own and the data folder's template has no
    place for them."""
    if any(text for _, text in extras) and EXTRA not in template.text:
        titles_ = ", ".join(repr(title) for title, text in extras if text)
        raise template.failed(
            f"the narrative has sections of its own ({titles_}) and the template has no {EXTRA}"
        )


_SCREEN_SQL = """
WITH m AS MATERIALIZED (
    SELECT metric, bool_or(period_months = 12) AS annual, bool_or(period_months = 3) AS quarter
    FROM metrics WHERE scope = ? GROUP BY metric
)
SELECT d.metric, d.label, d.category, d.definition, m.annual,
    d.metric IN (SELECT metric FROM saved_metrics WHERE status = 'confirmed') AS saved,
    (SELECT bool_or(quarter) FROM m) AS quarters
FROM metric_definitions d
JOIN m ON m.metric = d.metric
ORDER BY d.position
"""


def template_row(root: Path, name: str) -> dict[str, Any]:
    """A data-folder template (`fin.data_templates.shown`) with the hash of the one a report is
    built from, or the code and message when it cannot be used."""
    row = shown(root, name)
    try:
        if name in KINDS:
            row |= load_template(root, name).shown()
        else:
            applied(root, name)
    except FinError as error:
        row["problem"] = f"{error.code}: {error.message}"
    return row


def _own_sections(root: Path, company: str, scope: str, known: dict[str, str]) -> list[str]:
    """The titles of the health narrative's own sections, as it stands."""
    path = root / "reports" / company / scope / "narrative.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    return [title for title, body in split_with_extras(text, known)[1] if body]


def overview(root: Path, company: str) -> dict[str, Any]:
    """What the Reports screen shows: the template each report is built from, and the health
    report's sections in the default scope as the report builds them (a metric section shows the
    metrics with a fiscal-year row; the quarters section when quarters are loaded), and the
    narrative's own sections after the fixed ones."""
    templates = [template_row(root, name) for name in FILES]
    db = company_db_path(root, company)
    if not db.is_file():
        return {"templates": templates, "sections": []}
    scope = load_config(root).default_scope
    with connect(db) as con:
        found = remembered_dicts(con, _SCREEN_SQL, [scope])
        by_key = titles(found, own_titles(con))
    quarters = bool(found and found[0]["quarters"])
    shown = [{"title": FIXED["summary"], "metrics": [], "own": False}]
    for key, title in by_key.items():
        labels = [d["label"] for d in found if d["annual"] and section_of(d) == key]
        if labels:
            shown.append({"title": title, "metrics": labels, "own": False})
    if quarters:
        shown.append({"title": FIXED["quarters"], "metrics": [], "own": False})
    shown += [{"title": FIXED[k], "metrics": [], "own": False} for k in ("findings", "coverage")]
    known = {**SHIPPED, **report_titles(by_key)}
    shown += [
        {"title": t, "metrics": [], "own": True} for t in _own_sections(root, company, scope, known)
    ]
    return {"templates": templates, "sections": shown, "scope": scope}

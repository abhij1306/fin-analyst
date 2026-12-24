"""What a company has taught fin (MEMORY-10): every stored item that applies to it, with its status
and who decided it. The playbook entries and the value and source of each rule, the saved metrics
and checks (the company's own and those for every company), and what the data folder keeps for every
company: measures, column profiles and the data folder's templates. `fin status` shows it per
company; each list command (`fin playbook list`, `fin metric list`, `fin check list`, `fin measure
list`, `fin profile list`, `fin template list`) gives the detail of one kind."""

from pathlib import Path
from typing import Any

from fin.audit.errors import PlaybookUnreadable
from fin.checks.store import list_checks, shared_rows
from fin.checks.store import shown_row as check_row
from fin.data_templates import FILES, shown
from fin.extract.profiles import DATA_FOLDER
from fin.figures.measures import list_measures
from fin.metrics.saved import list_metrics
from fin.paths import company_db_path
from fin.playbook.resolve import DEFAULT, every_rule
from fin.services import playbook
from fin.services.profiles import list_profiles

SHARED = "every company"


def rules(root: Path, company: str) -> list[dict[str, Any]]:
    """The value and source of every playbook rule for the company."""
    found = every_rule(root, company)
    return [{"rule": r.rule, "value": r.shown, "source": r.source} for r in found]


def _playbook(root: Path, company: str) -> dict[str, Any]:
    try:
        book = playbook.show(root, company)
    except PlaybookUnreadable as error:
        return {"entries": [], "problem": f"{error.code}: {error.message}"}
    in_force = {e["id"] for e in book["in_force"]}
    keep = ("id", "status", "scope", "topic", "rule", "value", "decision", "actor", "decided_by")
    entries = [
        {k: e.get(k) for k in keep} | {"in_force": e["id"] in in_force}
        for e in book["in_force"] + book["proposed"] + book["other"]
    ]
    return {"entries": entries, "problem": None}


def _scope(shared: object) -> str:
    return SHARED if shared else "company"


def _metrics(root: Path, company: str, has_db: bool) -> list[dict[str, Any]]:
    found = list_metrics(root, company if has_db else None)
    keep = ("metric", "status", "unit", "actor")
    return [{k: m.get(k) for k in keep} | {"scope": _scope(m.get("shared"))} for m in found]


def _checks(root: Path, company: str, has_db: bool) -> list[dict[str, Any]]:
    found = list_checks(root, company) if has_db else [check_row(r) for r in shared_rows(root)]
    keep = ("name", "form", "status", "actor")
    return [{k: c.get(k) for k in keep} | {"scope": _scope(c.get("shared"))} for c in found]


def _templates(root: Path) -> list[dict[str, Any]]:
    rows = [shown(root, name) for name in FILES]
    keep = ("template", "path", "state", "proposed")
    return [{k: r[k] for k in keep} for r in rows if r["state"] != "fin's" or r["proposed"]]


def memory(root: Path, company: str) -> dict[str, Any]:
    """Every stored item that applies to `company`, by kind; a company with no database yet has only
    what is kept for every company."""
    has_db = company_db_path(root, company).is_file()
    book = _playbook(root, company)
    profiles = [p for p in list_profiles(root) if p["origin"] == DATA_FOLDER]
    keep = ("measure", "status", "unit_of_measure", "actor")
    return {
        "playbook": book,
        "rules": [] if book["problem"] else rules(root, company),
        "metrics": _metrics(root, company, has_db),
        "checks": _checks(root, company, has_db),
        "measures": [{k: m.get(k) for k in keep} for m in list_measures(root)],
        "profiles": [{k: p[k] for k in ("name", "kind", "status", "actor")} for p in profiles],
        "templates": _templates(root),
    }


def changed_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rules whose value is not fin's default."""
    return [r for r in rules if r["source"] != DEFAULT]


def format_memory(data: dict[str, Any], full: bool = True) -> list[str]:
    """The memory as lines of `fin status`: each kind with its items and their status; without
    `full` only the rules that are not at fin's default, and how many are."""
    book = data["playbook"]
    entries = [
        f"{e['id']} {'in force' if e['in_force'] else e['status']} ({e['scope']})"
        for e in book["entries"]
    ]
    rules = data["rules"] if full else changed_rules(data["rules"])
    rule_values = [f"{r['rule']} = {r['value']} ({r['source']})" for r in rules]
    if defaults := len(data["rules"]) - len(rules):
        rule_values.append(f"{defaults} at fin's default (`fin status --full` lists them)")
    kept = {
        f"measures ({SHARED})": [f"{m['measure']} {m['status']}" for m in data["measures"]],
        f"column profiles ({SHARED})": [f"{p['name']} {p['status']}" for p in data["profiles"]],
        f"templates in the data folder ({SHARED})": [_template(t) for t in data["templates"]],
    }
    lines = {
        "playbook": book["problem"] or _items(entries),
        "rules": _items(rule_values),
        "saved metrics": _items([_item(m["metric"], m) for m in data["metrics"]]),
        "saved checks": _items([_item(c["name"], c) for c in data["checks"]]),
        **{kind: _items(items) for kind, items in kept.items()},
    }
    return [
        "  memory (what fin was taught for this company):",
        *(f"    {kind}: {said}" for kind, said in lines.items() if full or said != "none"),
    ]


def _template(row: dict[str, Any]) -> str:
    return f"{row['template']} {row['state']}" + (", a version proposed" if row["proposed"] else "")


def _item(name: str, row: dict[str, Any]) -> str:
    return f"{name} {row['status']} ({row['scope']})"


def _items(items: list[str]) -> str:
    return "; ".join(items) if items else "none"

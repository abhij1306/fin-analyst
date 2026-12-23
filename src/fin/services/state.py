"""`fin status`: the one state command (SPEC-23 row 2). Per company, with or without an engagement:
what is loaded and what waits for the user (`fin.status`), the plan of the open engagement (what
applies, ran or is stale, `fin.services.plan`; None without one, and while playbook.toml cannot be
read, as the status says, since the plan reads its rules) and everything stored that applies
to it, with its status (`fin.services.memory`)."""

from typing import Any

from fin.audit.logger import Run
from fin.db.schema import kept_open
from fin.output.listed import slim
from fin.services.memory import changed_rules, format_memory, memory
from fin.services.plan import format_plan, grouped, plan
from fin.status import brief_checks, companies, format_status, status


def state(run: Run, company: str | None) -> list[dict[str, Any]]:
    """Each company's status with its engagement plan and its memory, read with the databases
    held open (`kept_open`)."""
    names = [company] if company is not None else companies(run.root)
    with kept_open(run.root, names):
        found = status(run, company)
        for one in found:
            name = one["company"]
            readable = one["playbook_problem"] is None
            one["plan"] = plan(run, name) if one["diligence"] is not None and readable else None
            one["memory"] = memory(run.root, name)
    return found


def brief(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The state for `fin status --json`: what waits only where something does, the plan by state
    (`fin.services.plan.grouped`) and the rules that are not at fin's default."""
    out = []
    for one in found:
        rules = one["memory"]["rules"]
        changed = changed_rules(rules)
        short = one | {
            "waiting": {kind: n for kind, n in one["waiting"].items() if n},
            "checks_not_run": brief_checks(one["checks_not_run"]),
            "plan": None if one["plan"] is None else grouped(one["plan"]),
            "memory": one["memory"]
            | {"rules": changed, "rules_at_default": len(rules) - len(changed)},
        }
        out += slim([short])
    return out


def format_state(found: list[dict[str, Any]], full: bool = True) -> str:
    if not found:
        return format_status(found)
    out: list[str] = []
    for one in found:
        out.append(format_status([one], full))
        if one["plan"] is not None:
            out += [f"  {line}" for line in format_plan(one["plan"], full)]
        out += format_memory(one["memory"], full)
    return "\n".join(out)

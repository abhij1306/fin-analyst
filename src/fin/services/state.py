"""`fin status`: the one state command (SPEC-23 row 2). Per company, with or without an engagement:
what is loaded and what waits for the user (`fin.status`), the plan of the open engagement (what
applies, ran or is stale, `fin.services.plan`; None without one, and while playbook.toml cannot be
read, as the status says, since the plan reads its rules) and everything stored that applies
to it, with its status (`fin.services.memory`)."""

from typing import Any

from fin.audit.logger import Run
from fin.db.schema import kept_open
from fin.services.memory import format_memory, memory
from fin.services.plan import format_plan, plan
from fin.status import companies, format_status, status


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


def format_state(found: list[dict[str, Any]]) -> str:
    if not found:
        return format_status(found)
    out: list[str] = []
    for one in found:
        out.append(format_status([one]))
        if one["plan"] is not None:
            out += [f"  {line}" for line in format_plan(one["plan"])]
        out += format_memory(one["memory"])
    return "\n".join(out)

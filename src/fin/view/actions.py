"""The decisions the deal page offers (docs/ui.md, "Presses"). A press on the page is a request;
`fin view apply` takes the presses Claude read from the page in one run of each service its CLI
command calls (`fin.services`), recorded with `via` "page" and the user as actor. That command is on
the user's decisions (`fin.decisions`), so the project hook asks the user before it runs: the
prompt, not the page, is what makes each decision the user's own."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fin.actor import USER
from fin.audit.errors import ActionInvalid
from fin.diligence import gates
from fin.services import decisions, reviews
from fin.services.result import ActionResult, Refused

ITEM_ID = re.compile(r"\d{1,18}", re.ASCII)
MAX_IDS = 500


@dataclass(frozen=True)
class Action:
    service: Callable[..., ActionResult]
    given: dict[str, Any] = field(default_factory=dict)
    reason: bool = False


ACTIONS: dict[str, Action] = {
    "finding-accept": Action(decisions.accept_findings),
    "gate-approve": Action(decisions.approve_gate),
    "mapping-confirm": Action(decisions.confirm_mappings),
    "mapping-reject": Action(decisions.reject_mappings),
    **{
        f"review-{verb}-{kind}": Action(service, {"kind": kind})
        for kind in reviews.KINDS
        for verb, service in (("confirm", reviews.confirm_items), ("reject", reviews.reject_items))
    },
    "adjust-accept": Action(decisions.decide_adjustments, {"target": "accepted"}),
    "adjust-reject": Action(decisions.decide_adjustments, {"target": "rejected"}, reason=True),
    "query-approve": Action(decisions.set_query_status, {"target": "approved"}),
    "query-sent": Action(decisions.set_query_status, {"target": "sent"}),
    "query-close": Action(decisions.set_query_status, {"target": "closed"}),
    "query-withdraw": Action(decisions.set_query_status, {"target": "withdrawn"}, reason=True),
}


def _target(name: str, item: str) -> str | list[int]:
    """A gate name for a gate approval, else the item ids (comma-separated)."""
    if name == "gate-approve":
        gate = item.upper()
        if gate not in gates.NAMES:
            raise ActionInvalid(f"unknown gate {item!r}; use one of {', '.join(gates.NAMES)}")
        return gate
    parts = item.split(",")
    if not 0 < len(parts) <= MAX_IDS or not all(ITEM_ID.fullmatch(p) for p in parts):
        raise ActionInvalid(f"{item[:60]!r} is not an item id")
    return [int(p) for p in parts]


def parse(press: str) -> tuple[Action, str | list[int], dict[str, Any]]:
    """`<action>:<ids or gate>[:<reason>]` as the action, its target and its arguments. E008 for an
    unknown action, a bad id or a missing reason; nothing runs."""
    name, _, rest = press.partition(":")
    item, _, reason = rest.partition(":")
    action = ACTIONS.get(name)
    if action is None:
        raise ActionInvalid(f"unknown action {name!r}; use one of {', '.join(ACTIONS)}")
    reason = reason.strip()
    if action.reason and not reason:
        raise ActionInvalid(f"{name} needs a reason: {name}:{item}:<reason>; nothing changed")
    if reason and not action.reason:
        raise ActionInvalid(f"{name} takes no reason: {name}:{item}; nothing changed")
    given = action.given | ({"reason": reason} if action.reason else {})
    return action, _target(name, item), given


def apply(root: Path, company: str, presses: list[str]) -> list[ActionResult]:
    """Every press checked first (E008 before anything runs), then each taken in order, its own
    audited run; a refusal stops the rest, since a later press may rely on an earlier one."""
    parsed = [parse(press) for press in presses]
    results: list[ActionResult] = []
    for action, target, given in parsed:
        results.append(action.service(root, company, target, via="page", actor=USER, **given))
        if isinstance(results[-1], Refused):
            break
    return results

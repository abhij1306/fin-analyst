"""The decisions the deal page offers (docs/ui.md, "Presses"). A press on the page is a request;
`fin view apply` takes the presses Claude read from the page in one run of each service its CLI
command calls (`fin.services`), recorded with `via` "page" and the user as actor. That command is on
the user's decisions (`fin.decisions`), so the project hook asks the user before it runs: the
prompt, not the page, is what makes each decision the user's own."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fin.actor import USER
from fin.audit.errors import ActionInvalid
from fin.diligence import gates
from fin.services import decisions, reviews
from fin.services.result import ActionResult, Refused
from fin.view import presses


@dataclass(frozen=True)
class Action:
    """What a press runs, and the tab of the page that offers it."""

    tab: str
    service: Callable[..., ActionResult]
    given: dict[str, Any] = field(default_factory=dict)
    reason: bool = False


ACTIONS: dict[str, Action] = {
    "finding-accept": Action("overview", decisions.accept_findings, {"rows": True}),
    "gate-approve": Action("overview", decisions.approve_gate),
    "mapping-confirm": Action("mappings", decisions.confirm_mappings),
    "mapping-reject": Action("mappings", decisions.reject_mappings),
    **{
        f"review-{verb}-{kind}": Action("mappings", service, {"kind": kind})
        for kind in reviews.KINDS
        for verb, service in (("confirm", reviews.confirm_items), ("reject", reviews.reject_items))
    },
    "adjust-accept": Action("bridge", decisions.decide_adjustments, {"target": "accepted"}),
    "adjust-reject": Action(
        "bridge", decisions.decide_adjustments, {"target": "rejected"}, reason=True
    ),
    "query-approve": Action("queries", decisions.set_query_status, {"target": "approved"}),
    "query-sent": Action("queries", decisions.set_query_status, {"target": "sent"}),
    "query-close": Action("queries", decisions.set_query_status, {"target": "closed"}),
    "query-withdraw": Action(
        "queries", decisions.set_query_status, {"target": "withdrawn"}, reason=True
    ),
}


def parse(text: str) -> tuple[Action, str | list[int], dict[str, Any], presses.Press]:
    """A press as its action, its target (item ids, or the gate of a gate approval), its arguments
    and its parts. E008 for an unknown action, a bad id or gate, or a missing reason; nothing
    runs."""
    press = presses.read(text)
    name, reason = press.action, press.reason
    action = ACTIONS.get(name)
    if action is None:
        raise ActionInvalid(f"unknown action {name!r}; use one of {', '.join(ACTIONS)}")
    if action.reason and not reason:
        raise ActionInvalid(f"{name} needs a reason after its hash; nothing changed")
    if reason and not action.reason:
        raise ActionInvalid(f"{name} takes no reason; nothing changed")
    given = action.given | ({"reason": reason} if action.reason else {})
    if name == "gate-approve":
        if press.items[0] not in gates.NAMES:
            raise ActionInvalid(
                f"unknown gate {press.items[0]!r}; use one of {', '.join(gates.NAMES)}"
            )
        return action, press.items[0], given, press
    if not press.items[0].isdigit():
        raise ActionInvalid(f"{press.items[0]!r} is not an item id")
    return action, [int(i) for i in press.items], given, press


def apply(root: Path, company: str, texts: list[str]) -> list[ActionResult]:
    """Each press (`fin.view.sync.check` reads them first) in order, its own audited run; a refusal
    stops the rest, since a later press may rely on an earlier one."""
    results: list[ActionResult] = []
    for action, target, given, _ in [parse(text) for text in texts]:
        results.append(action.service(root, company, target, via="page", actor=USER, **given))
        if isinstance(results[-1], Refused):
            break
    return results

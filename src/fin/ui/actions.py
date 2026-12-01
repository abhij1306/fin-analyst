"""The decisions a person takes in the UI and the deletion of a document (docs/product.md, "Web
UI").

Each entry names the service function its CLI command calls (`fin.services`): same run record
apart from `via`: audit log, backup, gate checks, masking and refusals. The actor is always the
user (`fin.actor.USER`), even when `fin ui` was started from inside Claude Code. The UI never
drafts or proposes (it edits and drops a draft finding, as `fin fdd finding update|drop`). A
refusal comes back as a Refused with its code and run_id, not raised."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fin.actor import USER
from fin.audit.errors import UiActionInvalid
from fin.data_templates import FILES
from fin.diligence import gates
from fin.services import dataroom, decisions, fdd, profiles, reviews, templates
from fin.services.files import (
    delete_documents,
    delete_figure_loads,
    delete_source_files,
    set_document_basis,
)
from fin.services.result import ActionResult

ITEM_ID = re.compile(r"\d{1,18}", re.ASCII)
MAX_IDS = 500

__all__ = ["ACTIONS", "Action", "decide"]


@dataclass(frozen=True)
class Action:
    screen: str
    service: Callable[..., ActionResult]
    given: dict[str, Any] = field(default_factory=dict)
    reason: bool = False
    choice: str | None = None
    needs_choice: bool = False
    many: bool = False
    named: tuple[str, ...] = ()


def _payroll_unit(
    root: Path, company: str, ids: list[int], *, unit: str, via: str, actor: str
) -> ActionResult:
    """The unit the user states for one payroll file (by its file_id). E008 for another unit."""
    if unit not in decisions.PAYROLL_UNITS:
        raise UiActionInvalid(f"{unit[:20]!r} is not annual or monthly; nothing recorded")
    [file_id] = ids
    return decisions.confirm_payroll_unit(
        root, company, str(file_id), unit=unit, via=via, actor=actor
    )


def _kind_actions() -> dict[str, Action]:
    """Confirm and reject for each review kind other than mapping items (`fin.services.reviews`).
    A confirm takes several ids: the kind's bulk confirm (`fin.ui.screens.bulk_ids`)."""
    out = {}
    for kind, spec in reviews.KINDS.items():
        given = {"kind": kind}
        choice = "choice" if spec.choice else None
        out[f"review-confirm-{kind}"] = Action(
            "mappings", reviews.confirm_items, given, choice=choice, many=True
        )
        out[f"review-reject-{kind}"] = Action("mappings", reviews.reject_items, given)
    return out


ACTIONS: dict[str, Action] = {
    "mapping-confirm": Action("mappings", decisions.confirm_mappings, choice="account"),
    "mapping-confirm-all": Action("mappings", decisions.confirm_mappings, many=True),
    "mapping-reject": Action("mappings", decisions.reject_mappings),
    "mapping-change": Action(
        "files", decisions.change_mapping, choice="account", needs_choice=True
    ),
    **_kind_actions(),
    "review-non-customer": Action("mappings", reviews.mark_non_customers),
    "finding-accept": Action("files", decisions.accept_findings, many=True),
    "document-delete": Action("files", delete_documents),
    "source-delete": Action("files", delete_source_files),
    "figures-delete": Action("files", delete_figure_loads),
    "document-audited": Action("files", set_document_basis, {"basis": "audited"}),
    "document-provisional": Action("files", set_document_basis, {"basis": "provisional"}),
    "query-approve": Action("queries", decisions.set_query_status, {"target": "approved"}),
    "query-sent": Action("queries", decisions.set_query_status, {"target": "sent"}),
    "query-close": Action("queries", decisions.set_query_status, {"target": "closed"}),
    "query-withdraw": Action(
        "queries", decisions.set_query_status, {"target": "withdrawn"}, reason=True
    ),
    "adjust-accept": Action("queries", decisions.decide_adjustments, {"target": "accepted"}),
    "adjust-reject": Action(
        "queries", decisions.decide_adjustments, {"target": "rejected"}, reason=True
    ),
    "gate-approve": Action("gates", decisions.approve_gate),
    "fdd-final": Action("findings", decisions.mark_fdd_findings),
    "fdd-draft": Action("findings", decisions.mark_fdd_findings, {"undo": True}),
    "reference-confirm": Action(
        "references", decisions.decide_reference_lines, {"target": "confirmed"}
    ),
    "reference-reject": Action(
        "references", decisions.decide_reference_lines, {"target": "rejected"}
    ),
    "dataroom-approve": Action("files", dataroom.approve_rows, many=True),
    "dataroom-undo": Action("files", dataroom.approve_rows, {"undo": True}),
    "dataroom-source": Action("files", dataroom.use_source, choice="path", needs_choice=True),
    "fdd-drop": Action("findings", fdd.drop_findings),
    "provision-confirm": Action(
        "findings", decisions.decide_provision_ledgers, {"target": "confirmed"}
    ),
    "provision-reject": Action(
        "findings", decisions.decide_provision_ledgers, {"target": "rejected"}
    ),
    "netdebt-item-accept": Action(
        "findings", decisions.decide_netdebt_items, {"target": "accepted"}
    ),
    "netdebt-item-reject": Action(
        "findings", decisions.decide_netdebt_items, {"target": "rejected"}, reason=True
    ),
    "payroll-unit": Action("files", _payroll_unit, choice="unit", needs_choice=True),
    "profile-confirm": Action("files", profiles.decide_ids, {"target": "confirmed"}),
    "profile-reject": Action("files", profiles.decide_ids, {"target": "rejected"}),
    "template-confirm": Action(
        "reports", templates.decide_names, {"target": "confirmed"}, named=tuple(FILES)
    ),
    "template-reject": Action(
        "reports", templates.decide_names, {"target": "rejected"}, named=tuple(FILES)
    ),
    "template-withdraw": Action(
        "reports", templates.decide_names, {"target": "withdrawn"}, named=tuple(FILES)
    ),
}


def _ids(action: Action, item: str) -> list[int]:
    parts = item.split(",") if action.many else [item]
    if not 0 < len(parts) <= MAX_IDS or not all(ITEM_ID.fullmatch(p) for p in parts):
        raise UiActionInvalid(f"{item[:60]!r} is not an item id")
    return [int(p) for p in parts]


def _target(action: Action, item: str) -> str | list[int] | list[str]:
    """A gate name for a gate approval, a name for an action on named items, else the item ids."""
    if action.named:
        if item not in action.named:
            raise UiActionInvalid(f"{item[:40]!r} is not one of {', '.join(action.named)}")
        return [item]
    if action.service is not decisions.approve_gate:
        return _ids(action, item)
    target = item.upper()
    if target not in gates.NAMES:
        raise UiActionInvalid(f"unknown gate {item!r}; use one of {', '.join(gates.NAMES)}")
    return target


def decide(
    root: Path, company: str, name: str, item: str, reason: str | None, chosen: str | None = None
) -> ActionResult:
    """Take one decision. E008 (no run) for an unknown action, a bad id or a missing reason or
    choice. `chosen` is the value the user picked (an account, a sector, a tax class)."""
    action = ACTIONS.get(name)
    if action is None:
        raise UiActionInvalid(f"unknown action {name!r}")
    reason = (reason or "").strip() or None
    chosen = (chosen or "").strip() or None
    if action.reason and reason is None:
        raise UiActionInvalid("give the reason; nothing changed")
    if action.needs_choice and chosen is None:
        raise UiActionInvalid(f"choose the {action.choice}; nothing changed")
    if chosen is not None and action.choice is None:
        raise UiActionInvalid(f"{name} takes no choice; nothing changed")
    target = _target(action, item)
    given = action.given | ({"reason": reason} if action.reason else {})
    if action.choice and chosen is not None:
        given[action.choice] = chosen
    return action.service(root, company, target, via="ui", actor=USER, **given)

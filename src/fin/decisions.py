"""The user's decisions: the `fin` commands only the user takes, or that change or remove what is
loaded (CLAUDE.md; docs/product.md, "Who acted"). The project hook `.claude/hooks/gate_guard.py`
asks the user before any of them, and before `fin sql --write`. `tests/unit/test_decisions.py`
fails when a command whose last word decides something (DECIDING_WORDS) is not on the list, so a
new kind of decision cannot be left off. `fin view apply` takes the decisions the user pressed on
the deal page, so it is one of them.
"""

DECISIONS: tuple[tuple[str, ...], ...] = (
    ("gate", "approve"),
    ("fdd", "finding", "final"),
    ("query", "approve"),
    ("query", "sent"),
    ("query", "close"),
    ("query", "withdraw"),
    ("adjust", "accept"),
    ("adjust", "reject"),
    ("adjust", "withdraw"),
    ("review", "confirm"),
    ("review", "reject"),
    ("findings", "accept"),
    ("provisions", "confirm"),
    ("provisions", "reject"),
    ("netdebt", "item", "accept"),
    ("netdebt", "item", "reject"),
    ("reference", "confirm"),
    ("reference", "reject"),
    ("playbook", "confirm"),
    ("playbook", "reject"),
    ("playbook", "withdraw"),
    ("profile", "confirm"),
    ("profile", "reject"),
    ("profile", "withdraw"),
    ("metric", "confirm"),
    ("metric", "reject"),
    ("metric", "withdraw"),
    ("check", "confirm"),
    ("check", "reject"),
    ("check", "withdraw"),
    ("measure", "confirm"),
    ("measure", "reject"),
    ("measure", "withdraw"),
    ("template", "confirm"),
    ("template", "reject"),
    ("template", "withdraw"),
    ("view", "apply"),
    ("engagement", "close"),
    ("parser", "use"),
    ("payroll", "confirm-unit"),
    ("sources", "use"),
    ("requests", "not-available"),
    ("map", "set"),
    ("playbook", "add"),
    ("fact", "state"),
    ("fact", "unstate"),
    ("fact", "correct"),
    ("document", "basis"),
    ("document", "delete"),
    ("document", "delete-source"),
    ("document", "delete-table"),
    ("figures", "delete"),
    ("delete",),
    ("restore",),
)
DECIDING_WORDS = frozenset(
    {"confirm", "reject", "withdraw", "approve", "accept", "final", "sent", "close", "apply"}
    | {"use", "confirm-unit", "delete", "delete-source", "delete-table", "restore", "correct"}
    | {"state", "unstate", "basis", "not-available"}
)

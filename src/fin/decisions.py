"""The user's decisions: the `fin` commands only the user takes (CLAUDE.md; docs/product.md, "Who
acted"). The project hook `.claude/hooks/gate_guard.py` asks the user before any of them.
`tests/unit/test_decisions.py` fails when a command whose last word decides something (confirm,
reject, withdraw, approve, accept, final, sent, close, apply, use) is on neither this list nor
`ON_THE_USERS_WORDS`, so a new kind of decision cannot be left off. `fin view apply` takes the
decisions the user pressed on the deal page, so it is one of them.

`ON_THE_USERS_WORDS` are commands that also act on what the user said but that Claude runs for
them: closing an engagement (gate G3 stops it), the PDF add-on, the unit of a payroll file and the
document a conflict uses. Each records the user's words or choice.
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
    ("review", "confirm"),
    ("review", "reject"),
    ("findings", "accept"),
    ("provisions", "confirm"),
    ("provisions", "reject"),
    ("netdebt", "item", "accept"),
    ("netdebt", "item", "reject"),
    ("reference", "confirm"),
    ("reference", "reject"),
    ("dataroom", "approve"),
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
)
ON_THE_USERS_WORDS: tuple[tuple[str, ...], ...] = (
    ("engagement", "close"),
    ("parser", "use"),
    ("payroll", "confirm-unit"),
    ("sources", "use"),
)
DECIDING_WORDS = frozenset(
    {"confirm", "reject", "withdraw", "approve", "accept", "final", "sent", "close", "apply"}
    | {"use", "confirm-unit"}
)

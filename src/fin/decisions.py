"""The user's decisions: the `fin` commands only the user takes (CLAUDE.md; docs/product.md, "Who
acted"). One list, read by the web UI chat (`fin.ui.chat_args`: refused there, the screens' buttons
take them) and by the project hook `.claude/hooks/gate_guard.py` (it asks the user before any of
them in a terminal). `tests/unit/test_decisions.py` fails when a command whose last word decides
something (confirm, reject, withdraw, remove, approve, accept, final, sent, close, use) is on
neither this list nor `ON_THE_USERS_WORDS`, so a new kind of decision cannot be left off.

`ON_THE_USERS_WORDS` are commands that also act on what the user said but that the assistant runs
for them (in the chat with the user's Allow once): closing an engagement (gate G3 stops it), the PDF
add-on, the unit of a payroll file and the document a conflict uses. Each records the user's words
or choice.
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
    ("metric", "confirm"),
    ("metric", "reject"),
    ("metric", "remove"),
    ("check", "confirm"),
    ("check", "reject"),
    ("check", "withdraw"),
    ("measure", "confirm"),
    ("measure", "reject"),
)
ON_THE_USERS_WORDS: tuple[tuple[str, ...], ...] = (
    ("engagement", "close"),
    ("parser", "use"),
    ("payroll", "confirm-unit"),
    ("sources", "use"),
)
DECIDING_WORDS = frozenset(
    {"confirm", "reject", "withdraw", "remove", "approve", "accept", "final", "sent", "close"}
    | {"use", "confirm-unit"}
)
GUIDANCE = (
    "The user's decisions are theirs alone: approve a gate, mark an FDD finding final or back to "
    "draft, approve/mark sent/close/withdraw a query, accept or reject an adjustment, a finding "
    "on filed data, a provision or a net debt item, confirm or reject a mapping, a reference "
    "line, a playbook entry, a column profile, a saved metric, a saved check or a measure, "
    "withdraw a playbook entry or a saved check, remove a saved metric, approve a data-room file. "
    "You propose; the user decides."
)

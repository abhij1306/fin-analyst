"""The user's decisions: the `fin` commands only the user takes (CLAUDE.md; docs/product.md, "Who
acted"). One list, read by the web UI chat (`fin.ui.chat_args`: refused there, the screens' buttons
take them) and by the project hook `.claude/hooks/gate_guard.py` (it asks the user before any of
them in a terminal). `tests/unit/test_decisions.py` fails when a command whose last word decides
something (confirm, reject, withdraw, approve, accept, final, sent, close, use) is on
neither this list nor `ON_THE_USERS_WORDS`, so a new kind of decision cannot be left off.

`ON_THE_USERS_WORDS` are commands that also act on what the user said but that the assistant runs
for them (in the chat with the user's Allow once): closing an engagement (gate G3 stops it), the PDF
add-on, the unit of a payroll file and the document a conflict uses. Each records the user's words
or choice. `ASKS` are the other commands the assistant does not run on its own: `fin sql` (a read
cannot be told from `--write` by a permission rule), the deletions, the commands that record what
the user said or change a figure (each says so in its help) and those that change fin itself. In the
chat, those and `ON_THE_USERS_WORDS` ask for Allow once; every other `fin` command is the
assistant's own work (a read or a proposal) and runs without asking (`fin.ui.chat_args`).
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
)
ON_THE_USERS_WORDS: tuple[tuple[str, ...], ...] = (
    ("engagement", "close"),
    ("parser", "use"),
    ("payroll", "confirm-unit"),
    ("sources", "use"),
)
ASKS: tuple[tuple[str, ...], ...] = (
    ("sql",),
    ("delete",),
    ("document", "delete"),
    ("document", "delete-source"),
    ("figures", "delete"),
    ("playbook", "add"),
    ("fact", "state"),
    ("fact", "unstate"),
    ("fact", "correct"),
    ("document", "basis"),
    ("engagement", "terms"),
    ("engagement", "rate"),
    ("engagement", "passthrough"),
    ("requests", "set"),
    ("forensic", "set"),
    ("update",),
    ("ui",),
)
DECIDING_WORDS = frozenset(
    {"confirm", "reject", "withdraw", "approve", "accept", "final", "sent", "close"}
    | {"use", "confirm-unit"}
)
GUIDANCE = (
    "The user's decisions are theirs alone: approve a gate, mark an FDD finding final or back to "
    "draft, approve/mark sent/close/withdraw a query, accept or reject an adjustment, a finding "
    "on filed data, a provision or a net debt item, confirm or reject a mapping or a reference "
    "line, confirm, reject or withdraw a playbook entry, a column profile, a saved metric, a "
    "saved check, a measure or a data-folder template, approve a data-room file. You propose; "
    "the user decides."
)

"""Who took an action (docs/product.md, SPEC-02): the user, or an AI provider acting for the user.
Stored as 'user' or 'ai:<provider>' (mapping decisions, run arguments, and read_by for figures and
rows an AI read). Readers test the prefix (`is_ai`, LIKE 'ai:%'), never one provider's name.

The actor is passed in by the command: the CLI passes `from_environment()`, because a `fin`
command run by Claude Code is Claude's; `fin view apply` passes USER, because a press is the
user's and the hook asks the user before it runs."""

import os

USER = "user"
CLAUDE = "ai:claude"
AI_PREFIX = "ai:"


def is_ai(actor: str) -> bool:
    return actor.startswith(AI_PREFIX)


def label(actor: str) -> str:
    """How output names an actor or reader: 'Claude' for ai:claude, 'the user' for user; any other
    value (fin, an add-on engine) as stored."""
    if actor == CLAUDE:
        return "Claude"
    if actor == USER:
        return "the user"
    return actor.removeprefix(AI_PREFIX)


def decided_by(actor: str, on_request: bool | None) -> str:
    """How output names who decided: the user, also when Claude ran the command because the user
    asked (`on_request`); a proposal is its author's."""
    return f"the user (entered by {label(actor)})" if on_request else label(actor)


def from_environment() -> str:
    """The CLI's actor: CLAUDE when Claude Code runs the command (CLAUDECODE is set), else USER.
    Only the CLI calls this; services take the actor as an argument."""
    return CLAUDE if os.environ.get("CLAUDECODE") else USER


def recorded(actor: str, decision: str) -> tuple[str, bool]:
    """(actor, on_request) for a mapping_decisions row. A proposal is the AI's own (CLAUDE today);
    any other decision an AI records was taken because the user asked."""
    if decision == "proposed":
        return CLAUDE, False
    return actor, is_ai(actor)

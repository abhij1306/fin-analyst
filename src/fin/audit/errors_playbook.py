"""The decision playbook's error classes (E710-E713, SPEC-22 section 0; the table is in
docs/errors.md). They are re-exported by `fin.audit.errors`, so import them from there like every
other error. Each stops the command: exit 2, nothing changed."""

from fin.audit.errors import FinError


class PlaybookEntryInvalid(FinError):
    """E710. `fin playbook add|propose|withdraw`: an empty decision or words, an unknown topic,
    scope, company, engagement or rule, a value the rule does not allow, a date that is not
    YYYY-MM-DD, `--replaces` naming an unknown, withdrawn or rejected entry, or a rule a confirmed
    entry of the same scope already sets without `--replaces` naming it. Nothing changed."""

    code = "E710"


class PlaybookChangeRefused(FinError):
    """E711. `fin playbook confirm|reject|withdraw`: an id that is not an entry, or a status
    change that is not allowed (confirm and reject need a proposed entry, withdraw a confirmed or
    proposed one; confirming one whose rule a confirmed entry of the same scope sets). Nothing
    changed."""

    code = "E711"


class PlaybookUnreadable(FinError):
    """E712. playbook.toml cannot be read (not TOML, or an entry with a missing, unknown or
    invalid field; the message names the line), or it changed while a command was changing it.
    Nothing changed."""

    code = "E712"


class PlaybookProposalsInvalid(FinError):
    """E713. `fin playbook propose`: the document is not a file, or the proposals file is not a
    JSON list of entries (decision, words, topic, section; optional scope, rule, value, date), or an
    entry in it is refused (the message names the entry). Nothing stored."""

    code = "E713"

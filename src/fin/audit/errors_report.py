"""The template error classes (E606-E607, SPEC-23 row 6; the table is in docs/errors.md). They are
re-exported by `fin.audit.errors`, so import them from there like every other error. Each stops the
command: exit 2."""

from fin.audit.errors import FinError

__all__ = ["TemplateChangeRefused", "TemplateUnconfirmed"]


class TemplateUnconfirmed(FinError):
    """E606. A command read a data-folder template (the data pack list or the inquiry
    checklist) that is not the text the user confirmed: put there by hand, before
    templates were confirmed, edited or removed outside fin. Neither it nor fin's own is used."""

    code = "E606"


class TemplateChangeRefused(FinError):
    """E607. `fin template`: an unknown template name, a text fin cannot use, a second proposal
    while one waits, or a move the lifecycle refuses (`fin.proposals`). Nothing changed."""

    code = "E607"

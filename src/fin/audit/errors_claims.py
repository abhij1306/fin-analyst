"""Error classes of management figures and source choices (E875, E876, E878; SPEC-22 items 1 and 2,
`fin.claims`, `fin.source_conflicts`; the table is in docs/errors.md). They are re-exported by
`fin.audit.errors`, so import them from there like every other error. Each stops the command:
exit 2."""

from fin.audit.errors import FinError


class ClaimRefused(FinError):
    """E875. `fin claims add`: an unknown measure, a period not in the open engagement, a product
    line on a measure that has none (or none on one that needs it), no source (a document and its
    page, or the user's words), or a value that is not a number. Nothing stored."""

    code = "E875"


class ClaimUnknown(FinError):
    """E876. `fin claims drop|query`: no management figure with that id in the open engagement, or
    one already dropped or already in a query that is not withdrawn. Nothing changed."""

    code = "E876"


class SourceChoiceRefused(FinError):
    """E878. `fin sources use`: the finding is not a cross-document finding of two documents of the
    same standing that disagree, the document is not one of them, or no words of the user's are
    given. Nothing changed."""

    code = "E878"

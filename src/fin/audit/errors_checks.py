"""The saved check error classes (E720-E722, SPEC-23 row 5; the table is in docs/errors.md).
They are re-exported by `fin.audit.errors`, so import them from there like every other error.
Each stops the command: exit 2."""

from fin.audit.errors import FinError


class SavedCheckInvalid(FinError):
    """E720. `fin check propose`: the check is refused (a name not usable or already used, an
    empty definition, SQL that is not one SELECT or fails, a column the form needs missing, a key
    repeated, an amount that is not exact). Nothing saved."""

    code = "E720"


class SavedCheckFailed(FinError):
    """E721. `fin forensic run` or `fin reconcile`: a confirmed saved check failed to run on the
    current data. The message names it; the other tests and reconciliations ran."""

    code = "E721"


class SavedCheckUnknown(FinError):
    """E722. `fin check confirm|reject|show` or `fin reconcile <co> check:<name>`: no saved check
    of that name for the company, or the status change is not allowed. Nothing changed."""

    code = "E722"

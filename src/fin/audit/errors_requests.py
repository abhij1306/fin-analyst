"""The information request list's error class (E884, SPEC-22 item 14; the table is in
docs/errors.md). It is re-exported by `fin.audit.errors`, so import it from there like every other
error. It stops the command: exit 2, nothing changed."""

from fin.audit.errors import FinError


class RequestItemInvalid(FinError):
    """E884. `fin requests`: the data pack list cannot be read or has an item with no title, an
    unknown kind, periods or priority; `fin requests set` names an item the list does not have or
    a due date that is not a date; `fin requests not-available` gets no words, an unknown kind or
    period, a file fin has, or a record that is already there (or is not, to withdraw). Nothing
    changed."""

    code = "E884"

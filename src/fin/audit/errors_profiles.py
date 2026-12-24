"""The column profile error classes (E106-E107, SPEC-23 row 1; the table is in docs/errors.md).
They are re-exported by `fin.audit.errors`, so import them from there like every other error. Each
stops the command: exit 2, nothing loaded or changed."""

from fin.audit.errors import FinError


class ProfileDraftInvalid(FinError):
    """E106. `fin profile propose`: the headers of the file give no draft, or the draft
    given is not TOML, names an unknown kind or field, has no header for a field the kind needs, a
    pattern that does not compile, a name that is not lower case letters, digits and `_`, or a name
    already used (a shipped profile's or an earlier proposal's). The message names the field, the
    header or the line. Nothing stored."""

    code = "E106"


class ProfileUnknown(FinError):
    """E107. `fin profile confirm|reject|show`: no column profile has that name or id, or the
    status change is not allowed (confirm and reject need a proposed profile; a shipped profile is
    not decided). Nothing changed."""

    code = "E107"

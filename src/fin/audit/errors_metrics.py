"""The saved metric and view refresh error classes (E508-E509, SPEC-23 row 3; the table is in
docs/errors.md). They are re-exported by `fin.audit.errors`, so import them from there like every
other error. Each stops the command: exit 2, nothing changed."""

from fin.audit.errors import FinError


class ViewRefreshFailed(FinError):
    """E508. `fin views refresh`, `fin update` or the first command after a change of fin's views
    (`ensure_database`) could not re-create the views of a database:
    a view or macro of the schema files failed on it, or a saved metric no longer compiles. The
    message names the database; its transaction was rolled back, so nothing changed."""

    code = "E508"


class SavedMetricStatus(FinError):
    """E509. `fin metric confirm|reject|remove`: the status change is not allowed (confirm and
    reject need a proposed metric; remove needs a confirmed one). Nothing changed."""

    code = "E509"

"""The report template error class (E605, SPEC-23 row 6; the table is in docs/errors.md). It is
re-exported by `fin.audit.errors`, so import it from there like every other error. It stops the
command: exit 2."""

from fin.audit.errors import ReportRenderFailed


class ReportTemplateFailed(ReportRenderFailed):
    """E605. `fin report`: the data folder's template (`templates/report/<name>.qmd`) cannot be
    read, has a placeholder fin does not fill, has no place for the narrative's own sections, or
    does not render. The shipped template is not used in its place; the last good report is
    kept."""

    code = "E605"

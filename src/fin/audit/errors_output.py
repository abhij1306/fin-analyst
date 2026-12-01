"""The output error class (E015; the table is in docs/errors.md). Re-exported by
`fin.audit.errors`, so import it from there like every other error."""

from fin.audit.errors import FinError


class OutputFailed(FinError):
    """E015. The run has ended, and its change is saved, but its result could not be printed:
    the terminal cannot show a character, or the output was closed (`| head`). `show` prints
    the code, the run_id and the next step to stderr instead."""

    code = "E015"

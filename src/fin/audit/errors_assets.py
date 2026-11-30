"""The fixed-asset register's error class (E882, SPEC-22 item 10; the table is in docs/errors.md).
It is re-exported by `fin.audit.errors`, so import it from there like every other error. It stops
the command: exit 2, nothing loaded."""

from fin.audit.errors import FinError


class FixedAssetRowInvalid(FinError):
    """E882. A fixed-asset register row with other cells but no asset id or asset class, a date put
    to use that is not a date in the profile's format, or a file with no asset row below its
    header. Nothing loaded."""

    code = "E882"

"""The operating figures, measures, packs and stock register error classes (E725-E728, E883,
E885; SPEC-23 row 7; the table is in docs/errors.md). They are re-exported by `fin.audit.errors`,
so import them from there like every other error. Each stops the command: exit 2."""

from fin.audit.errors import FinError


class FigureReadingInvalid(FinError):
    """E725. `fin figures load`: the reading is refused (a missing column, an unknown scope, a bad
    date, figure or source, a unit of measure other than the measure's, a figure read twice, no
    rows). The message names the CSV line. Nothing loaded."""

    code = "E725"


class MeasureUnknown(FinError):
    """E726. A measure is not in the dictionary or not confirmed (a reading or a saved metric names
    it), or the status change is not allowed (confirm or reject one that is not proposed). Nothing
    changed."""

    code = "E726"


class MeasureInvalid(FinError):
    """E727. `fin measure propose`: the measure is refused (a name not usable, already a measure,
    an account or a metric; no unit of measure or description). Nothing saved."""

    code = "E727"


class PackInvalid(FinError):
    """E728. `fin pack show|propose`: no pack of that name, or its proposals file cannot be read
    or is not in the shape the propose commands take. Nothing proposed."""

    code = "E728"


class StockRowInvalid(FinError):
    """E883. `fin ingest --kind stock`: a stock summary row with no item, stock group or unit of
    measure, or a file with no item row (an amount that is not a number is E204). Nothing loaded."""

    code = "E883"


class StockGroupInvalid(FinError):
    """E885. `fin map stock` or `fin review ... --stock`: a proposal or a decision on a stock group
    is refused (a group not loaded, an inventory class that is not an account under inventories,
    an unknown id). Nothing changed."""

    code = "E885"

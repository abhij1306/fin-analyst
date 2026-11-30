"""The evidence class of a figure or finding (SPEC-22 item 1), the Python twin of the SQL macros in
db/schema/evidence.sql: `confirmed` (an audited document, or the books and registers of an audited
period), `management` (an unaudited or provisional document, the stub, a management figure, a figure
the user stated without naming an audited source), `inference` (computed on an assumption or a
choice not confirmed) or `open` (needed and missing). A computed figure takes the weakest class of
its inputs. Outputs print the class beside every figure that is not confirmed."""

from collections.abc import Iterable

CLASSES = ("confirmed", "management", "inference", "open")


def evidence_class(present: bool, basis: str | None, assumption: str | None) -> str:
    """As the SQL macro `evidence_class`: open when missing, inference on an assumption, confirmed
    from an audited basis, else management."""
    if not present:
        return "open"
    if assumption is not None:
        return "inference"
    return "confirmed" if basis == "audited" else "management"


def weakest(classes: Iterable[str | None]) -> str:
    """The weakest of the classes given (None skipped); open when there is none."""
    ranks = [CLASSES.index(c) for c in classes if c is not None]
    return CLASSES[max(ranks)] if ranks else "open"


def shown(text: str, cls: str | None) -> str:
    """The figure's text with its class beside it when it is not confirmed: "1,200 (management)"."""
    return text if cls == "confirmed" or not text else f"{text} ({cls or 'open'})"

"""The evidence classes of a figure or finding (SPEC-22 item 1), computed by the SQL macros in
db/schema/evidence.sql: `confirmed` (an audited document, or the books and registers of an audited
period), `management` (an unaudited or provisional document, the stub, a management figure, a figure
the user stated without naming an audited source), `inference` (computed on an assumption or a
choice not confirmed) or `open` (needed and missing). A computed figure takes the weakest class of
its inputs. Outputs print the class beside every figure that is not confirmed."""

CLASSES = ("confirmed", "management", "inference", "open")


def shown(text: str, cls: str | None) -> str:
    """The figure's text with its class beside it when it is not confirmed: "1,200 (management)"."""
    return text if cls == "confirmed" or not text else f"{text} ({cls or 'open'})"

"""Constants, patterns and records of the PDF statement reader (see fin.extract.pdf)."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from fin.audit.errors import DocumentFailure

Word = dict[str, Any]
Line = list[Word]

_SCOPE = r"(?:(standalone|consolidated)\s+)?"
_TITLE_TAIL = r"\s*(?:$|\(|(?:as\s+(?:at|on)|for|of)\b)"
_AUDITED = r"(?:(?:un-?\s*audited|audited|reviewed)\s+)?"
STATEMENT_TITLES = (
    ("balance_sheet", re.compile(rf"^{_SCOPE}balance\s+sheet{_TITLE_TAIL}", re.I)),
    (
        "profit_and_loss",
        re.compile(
            rf"^{_SCOPE}(?:statement\s+of\s+{_SCOPE}profit\s+(?:and|&)\s+loss"
            rf"|profit\s+(?:and|&)\s+loss\s+(?:account|statement)){_TITLE_TAIL}",
            re.I,
        ),
    ),
    (
        "cash_flow",
        re.compile(
            rf"^{_SCOPE}(?:statement\s+of\s+{_SCOPE}cash\s+flows?|cash\s+flows?\s+statement)"
            rf"{_TITLE_TAIL}",
            re.I,
        ),
    ),
    (
        "profit_and_loss",
        re.compile(
            rf"^{_SCOPE}statement\s+of\s+{_AUDITED}{_SCOPE}{_AUDITED}financial\s+results\b",
            re.I,
        ),
    ),
    (
        "balance_sheet",
        re.compile(rf"^{_SCOPE}statement\s+of\s+{_SCOPE}assets\s+(?:and|&)\s+liabilities", re.I),
    ),
    ("notes", re.compile(r"^notes\b", re.I)),
)
_RESULTS_TITLE = re.compile(r"financial\s+results\b", re.I)
_NUMBERED = re.compile(r"^\d{1,2}\s*[.)]\s*")
_OTHER_TITLE = re.compile(r"\bstatement\b|\breport\b|^notes\b|\bnotes\s+(?:to|forming)\b", re.I)
TITLE_LINES = 6
UNREAD_FIGURE_LINES = 5
_STATEMENT_WORDS = re.compile(
    r"\b(?:balance\s+sheet|statement\s+of\s+assets\s+(?:and|&)\s+liab\w*|profit\s+(?:and|&)\s+loss"
    r"|statement\s+of\s+cash\s*flows?|cash\s*flows?\s+statement|financial\s+results"
    r"|cash\s*flows?\s+from\s+operating\s+activities)\b",
    re.I,
)
TITLE_WORDS = 5
NAMED_LINES = 12
FIGURE_TEXT = re.compile(r"\d[,.]\d")
LABEL_LINES = 4

_ORDINAL = r"(?:st|nd|rd|th)?"
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4})\b")
_DAY_FIRST = re.compile(
    rf"\b(\d{{1,2}}){_ORDINAL}[\s,.-]*([a-z]{{3,9}})\.?[\s,.-]*(\d{{4}}|\d{{2}})\b", re.I
)
_MONTH_FIRST = re.compile(rf"\b([a-z]{{3,9}})\.?\s*(\d{{1,2}}){_ORDINAL}\s*,?\s*(\d{{4}})\b", re.I)
_FY_RANGE = re.compile(r"\b(\d{4})\s*[-–]\s*(\d{2}|\d{4})\b")
_NUMBER = re.compile(r"^\(?-?(?:[\d,]*\d(?:\.\d+)?|\.\d+)\)?$")
_DASH = re.compile(r"^[-–—]$")
_YEAR = re.compile(r"^(19|20)\d\d$")
_NOTE_REF = re.compile(r"^\d{1,3}(\.\d{1,2})?[a-z]?(\([a-z0-9]{1,4}\))*$|^&$|^and$", re.I)
SUB_HEADING = re.compile(r"^\(?\s*[a-z]{1,4}\s*\)", re.I)
_WORDY = re.compile(r"[a-z]{3}", re.I)
_NOTES_BLOCK = re.compile(r"^notes?\s*:?$", re.I)

LINE_TOLERANCE = 3.0
COLUMN_TOLERANCE = 12.0
WORD_GAP = 6.0
HEADER_GAP = 12.0
HEADER_LINES = 5
WRAP_FACTOR = 0.8
SPREAD_STRADDLE = 2
INDENT = 2.0
TOUCHING = 0.5
SPLIT_GAP = 2.5
_FIGURE_PART = re.compile(r"^\(?[\d,.]+\)?$|^\($")
_FIGURE = re.compile(r"^\(?-?(?:\d{1,3}(?:,\d{2,3})*|\d+)(?:\.\d+)?\)?$")
_DANGLING = re.compile(r"\b(and|or|of|to|than|in|for|the|from|with|on|by)$", re.I)


@dataclass(frozen=True)
class PdfValue:
    label: str
    fiscal_year: str
    period: str
    months: int
    period_end: date
    raw: str
    value: Decimal
    rupees: Decimal
    unit: str
    page: int
    bbox: tuple[float, float, float, float]
    statement: str
    scope: str | None
    section: str
    note: str | None
    unit_given: bool = False


@dataclass(frozen=True)
class SkippedPage:
    page: int
    statement: str
    error: DocumentFailure

    def as_dict(self) -> dict[str, object]:
        return {
            "page": self.page,
            "statement": self.statement,
            "code": self.error.code,
            "reason": self.error.message,
        }


@dataclass(frozen=True)
class PdfExtraction:
    values: list[PdfValue]
    skipped: list[SkippedPage] = field(default_factory=list)


@dataclass
class Column:
    period_end: date
    x0: float
    x1: float
    months: int | None = None
    period: str | None = None

    @property
    def key(self) -> str:
        """Tells apart the columns of one header (two can end on the same date)."""
        return f"{self.period_end.isoformat()}|{self.months}"

    @property
    def label(self) -> str:
        """The column's name in a Markdown table: its period ('FY25') when resolved, else its
        length and date (no fiscal year start is assumed)."""
        if self.period:
            return self.period
        if self.months in (None, 12):
            return f"year to {self.period_end}"
        return f"{self.months or 'YTD'}M to {self.period_end}"

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class _Row:
    label: str
    values: dict[str, Word]
    columns: list[Column]
    section: str
    note: str | None
    top: float
    height: float
    wrapped: bool


@dataclass
class _Page:
    number: int
    statement: str
    scope: str | None
    unit: str
    columns: list[Column]
    failed: DocumentFailure | None = None
    unit_given: bool = False

"""The periods an Excel header cell names (see `fin.extract.excel`): a date, a month, a financial
year, or a span such as "Apr-Sep 2025" or "H1 FY26"."""

import calendar
import re
from datetime import date, datetime, timedelta
from typing import Any

from fin.extract.periods import MONTHS, NUMBERS
from fin.periods import Calendar, month_end, months_between, shift

_PREFIX = re.compile(
    r"^(?:(?:as\s+(?:at|on)|(?:for\s+the\s+)?(?:(?:financial\s+)?year|period|quarter"
    r"|half[\s-]*year|(?:\d{1,2}|" + "|".join(NUMBERS) + r")\s+months?)\s+(?:ended|ending)"
    r"(?:\s+on)?|ytd|year\s+to\s+date)\s+)?"
)
_DATES = (
    (re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})$"), "dmy"),
    (re.compile(r"^(\d{1,2})(?:st|nd|rd|th)?[\s.,-]+([a-z]{3,9})[\s.,'-]+(\d{4}|\d{2})$"), "dmy"),
    (re.compile(r"^([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})$"), "mdy"),
)
_MONTH = re.compile(r"^([a-z]{3,9})[\s.,'-]+(\d{4}|\d{2})$")
_YEAR = re.compile(r"^(?:f\.?\s*y\.?|financial\s+year)[\s:-]*'?(\d{4}|\d{2})$")
_YEARS = re.compile(
    r"^(?:(?:for\s+the\s+)?(?:f\.?\s*y\.?|financial\s+year|year)[\s:-]*)?(\d{4})\s*[-–/]\s*"
    r"(\d{4}|\d{2})$"
)
_PART = re.compile(
    r"^(?:(h1|h2|1h|2h|q[1-4]|[369]m)[\s:-]*(\S.*)|(\S.*?)[\s:-]+(h1|h2|1h|2h|q[1-4]|[369]m))$"
)
_PART_MONTHS = {
    "h1": (6, 6), "1h": (6, 6), "h2": (12, 6), "2h": (12, 6), "q1": (3, 3), "q2": (6, 3),
    "q3": (9, 3), "q4": (12, 3), "3m": (3, 3), "6m": (6, 6), "9m": (9, 9),
}  # fmt: skip
_FOR_THE = re.compile(
    r"^(?:for\s+)?(?:the\s+)?(?:half[\s-]*year|year|quarter|period)\s+(?:from\s+)?(?=\w)"
)
_BETWEEN = re.compile(r"\s+(?:to|-|–)\s+")
_MONTHS_SPAN = re.compile(r"^([a-z]{3,9})\.?\s*(?:-|–|\bto\b)\s*([a-z]{3,9})[\s.,'-]+(\S.*)$")
_STATUS_WORD = r"(?:(?:un-?\s?)?audited|reviewed|re-?stated|provisional)"
_STATUS = re.compile(
    rf"\s*[(\[]\s*{_STATUS_WORD}(?:\s*(?:,|&|and)\s*{_STATUS_WORD})?\s*[)\]]$|[\s*#^@]+$"
    rf"|(?<=\d)\s+{_STATUS_WORD}$"
)
_RESTATED = re.compile(r"^re-?stated\s+")
_MONEY = re.compile(r"[\s,(\[]+(?:amounts?\s*)?[(\[]?\s*(?:in\s+)?(?:₹|rs\b|inr\b|rupees\b)")
_MONEY_WORDS = frozenset(
    {"amount", "amounts", "in", "rs", "inr", "rupees", "hundred", "hundreds", "thousand",
     "thousands", "000", "000s", "lakh", "lakhs", "lac", "lacs", "crore", "crores", "cr", "crs",
     "million", "millions", "mn"}
)  # fmt: skip
_DATED = re.compile(
    r"\b(?:19|20)\d{2}\b|\bfy\s*'?\d{2}\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-' ]\d{2}\b"
)
APRIL_TO_MARCH = Calendar(4, [])


def text_of(value: Any) -> str:
    """A header cell's text: lower case, spaces collapsed, a trailing "(Unaudited)" / "(Audited)"
    / "(Reviewed)" / "(Restated)" / "(Provisional)" or asterisk removed; '' for a blank or
    non-text cell."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.lower().split())
    while (bare := _STATUS.sub("", text)) != text:
        text = bare
    return text


def year_named(text: str, cal: Calendar) -> date | None:
    """The end of the financial year a header names ("FY25", "2024-25", "F.Y. 2024-25")."""
    years = _YEARS.match(text)
    if years is not None:
        start, end = int(years.group(1)), int(years.group(2))
        if end % 100 != (start + 1) % 100:
            return None
    else:
        year = _YEAR.match(text)
        if year is None:
            return None
        end = int(year.group(1))
    named = cal.by_label.get(f"FY{end % 100:02d}")
    return named.end if named else None


def span_named(text: str, cal: Calendar = APRIL_TO_MARCH) -> tuple[date, int] | None:
    """The last day and the months of the span a header names: "Apr-Sep 2025", "1 April 2025 to
    30 September 2025", "H1 FY26", "Q2 2025-26", "9M FY26"."""
    part = _PART.match(text)
    if part is not None:
        name, year_text = part.group(1) or part.group(4), part.group(2) or part.group(3)
        year = cal.year_of(end) if (end := year_named(year_text, cal)) else None
        if year is None:
            return None
        last, months = _PART_MONTHS[name]
        return shift(year.start, last) - timedelta(days=1), months
    ends = [_day_in(half) for half in _BETWEEN.split(_FOR_THE.sub("", text))]
    if len(ends) == 2 and ends[0] and ends[1] and ends[0] < ends[1]:
        return ends[1], months_between(shift(ends[0], 0), ends[1])
    span = _MONTHS_SPAN.match(text)
    if span is None or not {span.group(1), span.group(2)} <= MONTHS.keys():
        return None
    first, last = MONTHS[span.group(1)], MONTHS[span.group(2)]
    year_end = year_named(span.group(3), cal)
    end = _day_in(f"{span.group(2)} {span.group(3)}")
    if year_end is not None:
        end = month_end(shift(year_end, (last - year_end.month) % -12))
    return (end, (last - first) % 12 + 1) if end is not None else None


def _date_in(value: Any, cal: Calendar = APRIL_TO_MARCH) -> date | None:
    """The date a header cell holds or names, if any: a month's last day for "Mar-25"."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = period_text(value)
    span = span_named(text, cal)
    if span is not None:
        return span[0]
    named = year_named(text, cal)
    return named if named is not None else _day_in(_PREFIX.sub("", text, count=1))


def period_text(value: Any) -> str:
    """A header cell's text without "restated" and without the unit after it ("H2 FY26 (Rs in
    Lakhs)" is "h2 fy26")."""
    text = _RESTATED.sub("", text_of(value))
    money = _MONEY.search(text)
    if money and _MONEY_WORDS.issuperset(re.findall(r"[a-z0-9]+", text[money.start() :])):
        return text_of(text[: money.start()])
    return text


def _day_in(text: str) -> date | None:
    month = _MONTH.match(text)
    if month is not None and month.group(1) in MONTHS:
        year, number = _full_year(month.group(2)), MONTHS[month.group(1)]
        return date(year, number, calendar.monthrange(year, number)[1])
    for pattern, order in _DATES:
        match = pattern.match(text)
        if match is None:
            continue
        a, b, c = match.groups()
        day, month_name = (a, b) if order == "dmy" else (b, a)
        number = int(month_name) if month_name.isdigit() else MONTHS.get(month_name, 0)
        try:
            return date(_full_year(c), number, int(day))
        except ValueError:
            return None
    return None


def _full_year(digits: str) -> int:
    return int(digits) + 2000 if len(digits) == 2 else int(digits)


def parse_period(value: Any, cal: Calendar = APRIL_TO_MARCH) -> date | None:
    """The period end a header cell names, or None if it is not a period header. A period ends on
    a month's last day (as on the PDF path): any other date is not a period header."""
    found = _date_in(value, cal)
    if found is None or found.day != calendar.monthrange(found.year, found.month)[1]:
        return None
    return found


def header_value(cell: Any) -> Any:
    """A header cell's value; the last day of the month for a date Excel shows as a month only
    ("Mar-25", stored as 1 March)."""
    value = cell.value
    if not isinstance(value, datetime) or value.day != 1:
        return value
    shown = re.sub(r"\[[^\]]*\]|\"[^\"]*\"", "", cell.number_format).lower()
    if "d" in shown or "mmm" not in shown:
        return value
    return value.replace(day=calendar.monthrange(value.year, value.month)[1])


def is_dated(value: Any, cal: Calendar) -> bool:
    """Whether a header cell names a date or a year, period end or not."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 1900 <= value <= 2100
    return _date_in(value, cal) is not None or bool(_DATED.search(text_of(value)))

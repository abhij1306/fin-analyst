"""Reporting periods of a column, shared by the PDF and Excel extractors, readings and ingest.

A fact belongs to one period of the company's calendar (`fin.periods`; April to March in these
examples): a year (`FY25`, its months as defined: fifteen for a long first year), or a part of a
twelve-month year: `FY26-Q1` ... `FY26-Q4`, `FY26-H1`, `FY26-H2`, `FY26-9M`.

A balance sheet is a point in time: its period is the year or part of a year it closes (30 Sep
2025 -> `FY26-H1`, 31 Mar 2025 -> `FY25`). The length of a flow column (profit and loss, cash
flow) comes from its header words: "Quarter ended", "Three months ended", "Half year ended", "Six
months ended", "Nine months ended", "Fifteen months ended", "Year ended", or "Year to date" /
"Period ended" (from the start of its year to the column's date). A column of a year's length that
ends on no year of the calendar is the company's year as filed and is defined (a change of year
end). A flow column whose header names no length is a year only when it ends on a year end;
otherwise the period is not detected (E202).
"""

import re
from datetime import date, timedelta

from fin.audit.errors import FinError, PeriodsNotDetected, SourcePeriodInvalid
from fin.periods import FIRST, LAST, Calendar, Period, months_between, shift

YEAR_LABEL = r"FY\d{2}T*"
PERIOD = YEAR_LABEL + r"(?:-(?:Q[1-4]|H[12]|9M))?"
STUB_LABEL = YEAR_LABEL + r"-YTD-[A-Z]{3}"
STATEMENTS = ("balance_sheet", "profit_and_loss", "cash_flow")
MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
YEAR_TO_DATE = 0

NUMBERS = {
    word: n
    for n, word in enumerate(
        ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
         "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
         "nineteen", "twenty"),
        start=1,
    )
}  # fmt: skip
_COUNT = re.compile(r"\b(\d{1,2}|" + "|".join(NUMBERS) + r")\s+months?\b", re.I)
_LENGTHS = (
    (re.compile(r"\bhalf[\s-]*year", re.I), 6),
    (re.compile(r"\bquarter", re.I), 3),
    (re.compile(r"\byear\s+to\s+date\b|\bperiod\b", re.I), YEAR_TO_DATE),
    (re.compile(r"\byear", re.I), 12),
)
PHRASE = re.compile(
    r"^(?:for\s+the\s+)?(?:(?:current|previous|preceding|corresponding|accounting|financial)\s+)*"
    r"(?:quarter|half[\s-]*year|year|period|(?:\d{1,2}|" + "|".join(NUMBERS) + r")\s+months?)"
    r"(?:\s+(?:ended|ending|to\s+date|figures))*(?:\s+for\s+current\s+period\s+ended)?"
    r"(?:\s+in\s+the\s+previous\s+year)?\s*:?$",
    re.I,
)


def months_in(text: str) -> int | None:
    """The period length a header names in months ("Nine months ended" 9, "Quarter ended" 3,
    "Fifteen months ended" 15, "Year ended" 12), YEAR_TO_DATE, or None if it names none ("0
    months" names none: it is never read as year to date)."""
    count = _COUNT.search(text)
    if count is not None:
        word = count.group(1).lower()
        months = NUMBERS[word] if word in NUMBERS else int(word)
        return months or None
    for pattern, months in _LENGTHS:
        if pattern.search(text):
            return months
    return None


def column_period(
    cal: Calendar, statement: str, period_end: date, months: int | None, *, where: str
) -> Period:
    """The period of a column: a balance sheet's from its date, a flow column's from its header
    words (`months`). A column of a year's length (twelve months, or a length such as fifteen
    months) that ends on no year of the calendar is a year as the company filed it: it is defined
    in `cal` (`fin.periods`), and so is a year a flow column states as one: the company's
    documents define its years. A year the database defines differently gives way in `cal`
    (`define_year`). E202 when a flow column names no length and does not end on a year end, or a
    part of a year does not line up with its year."""
    year = cal.year_of(period_end)
    if year is None:
        raise PeriodsNotDetected(f"{where}: the column ending {period_end.isoformat()} is outside "
                                 "the years 2000 to 2099")  # fmt: skip
    at_end = year.end == period_end
    if at_end and statement == "balance_sheet":
        return year
    if at_end and months in (None, YEAR_TO_DATE, year.months):
        return define_year(cal, (year.start, year.end), where, None)
    if statement != "balance_sheet" and months is not None and months >= 12:
        start = shift(period_end + timedelta(days=1), -months)
        return define_year(cal, (start, period_end), where, None)
    if statement == "balance_sheet" or months == YEAR_TO_DATE:
        months = months_between(year.start, period_end)
    if months is None:
        raise PeriodsNotDetected(
            f"{where}: the column ending {period_end.isoformat()} does not say whether it is a "
            "quarter, half year, nine months or year (no 'Quarter ended' / 'Half year ended' / "
            "'Year ended' above it)"
        )
    found = cal.part(period_end, months)
    if found is None or found.fiscal_year != year.period:
        raise PeriodsNotDetected(
            f"{where}: a {months}-month period ending {period_end.isoformat()} does not line up "
            f"with the year {year.period} ({year.start.isoformat()} to {year.end.isoformat()})"
        )
    return found


def column_periods(
    cal: Calendar, statement: str, columns: list[tuple[date, int | None]], *, where: str
) -> list[Period]:
    """`column_period` of each (period end, months) of one header, in order; the columns of a
    year's length first, so a year they define names the other columns too. The years go into
    `cal` only when every column is named (a header that fails defines nothing)."""
    order = sorted(range(len(columns)), key=lambda n: (columns[n][1] or 0) < 12)
    trial = cal.copy()
    found = {n: column_period(trial, statement, *columns[n], where=where) for n in order}
    cal.adopt(trial)
    return [found[n] for n in range(len(columns))]


def define_year(
    cal: Calendar,
    span: tuple[date, date],
    where: str,
    error: type[FinError] | None = SourcePeriodInvalid,
) -> Period:
    """The year from the first to the last day of `span`, defined in `cal`. A year it overlaps
    that the database defines differently gives way in `cal` (the document is read as it states
    its years; the load holds it with a `period_conflict` finding, `fin.period_conflicts`).
    `error` (E808) when a source export's year overlaps one (`error` None: give way), and when
    the year is outside 2000 to 2099 (E202 for a document's column)."""
    start, end = span
    if not FIRST.year <= end.year <= LAST.year:
        raise (error or PeriodsNotDetected)(
            f"{where}: it states a year from {start.isoformat()} to {end.isoformat()}, outside the "
            "years 2000 to 2099. Nothing loaded"
        )
    clash = cal.overlapping(start, end)
    if clash is not None and error is not None:
        raise error(
            f"{where}: it states a year from {start.isoformat()} to {end.isoformat()}, which "
            f"overlaps the year defined from {clash[0].isoformat()} to {clash[1].isoformat()} "
            "(`fin period list`). Nothing loaded"
        )
    return cal.define(start, end)

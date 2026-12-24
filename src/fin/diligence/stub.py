"""The current-year stub of an engagement (`fin engagement open ... --stub FY27-H1`).

A stub is a year-to-date period after the last annual period in scope, built from unaudited
management data (its trial balance and Ledger Vouchers). It must start with the year of the
company's calendar (`fin.periods`) right after the last annual period and end before that year's
last month (a full year is an annual period). It has the calendar's own name, the one its
statements load under (`FY27-Q1`, `FY27-H1`, `FY27-9M`), so the same months never carry two names;
only a stub that is no part of the calendar is named by its end month (`FY27-YTD-AUG`: the first
day of FY27 to the last of August). Its figures are labelled `UNAUDITED` wherever they show and
are never annualised: base figures and growth use the audited years only.
"""

import re
from dataclasses import dataclass
from datetime import date

from fin.extract.periods import MONTHS, YEAR_LABEL
from fin.periods import Calendar, month_end, shift

UNAUDITED = "unaudited management accounts"
STUB = re.compile(r"^(" + YEAR_LABEL + r")-(?:YTD-([A-Z]{3})|Q1|H1|9M)$")
ABBREVIATIONS = {number: name.upper() for name, number in MONTHS.items() if len(name) == 3}


@dataclass(frozen=True)
class Stub:
    name: str
    start: date
    end: date


def parse_stub(text: str, periods: list[str], cal: Calendar) -> Stub:
    """'FY27-H1' or 'FY27-YTD-SEP' -> Stub('FY27-H1', 2026-04-01, 2026-09-30) with April years.
    Raises ValueError unless it ends before the last month of the year of the company's calendar
    `cal` right after the last of `periods` (annual periods, sorted). A month is the last one of
    that name in the year (`FY24-YTD-FEB` of a year from January 2023 to March 2024 ends in
    February 2024)."""
    match = STUB.match(text.strip().upper())
    month = next((n for n, name in ABBREVIATIONS.items() if match and name == match[2]), None)
    if match is None or (match[2] and month is None):
        raise ValueError(
            f"{text!r} is not a stub period; name it as part of its fiscal year, e.g. FY27-H1, "
            "or by its end month, e.g. FY27-YTD-AUG"
        )
    last = cal.by_label.get(periods[-1])
    year = next((y for y in cal.years if last and y.ordinal == last.ordinal + 1), None)
    if year is None or year.label != match[1]:
        after = year.label if year else "none"
        raise ValueError(
            f"the stub {match[0]} must be in the fiscal year right after the last annual period "
            f"{periods[-1]} ({after})"
        )
    if month is None:
        part = cal.by_label.get(match[0])
        if part is None:
            raise ValueError(f"{year.label} is not twelve months: it has no {match[0]}")
        return Stub(part.label, part.start, part.end)
    ends = [month_end(shift(year.start, n)) for n in range(year.months)]
    end = max(d for d in ends if d.month == month)
    if end >= year.end:
        raise ValueError(
            f"the stub {match[0]} ends on the fiscal year's last month: that is the annual "
            f"period {year.label}; give it in --periods"
        )
    part = cal.find(year.start, end)
    return Stub(part.label if part else match[0], year.start, end)

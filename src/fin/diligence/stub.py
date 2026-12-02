"""The current-year stub of an engagement (`fin engagement open ... --stub FY27-YTD-SEP`).

A stub is a year-to-date period after the last annual period in scope, built from unaudited
management data (its trial balance and Ledger Vouchers). It is named by its fiscal year and end
month: `FY27-YTD-SEP` runs from the first day of FY27 to the last day of September in it. It must
be the year of the company's calendar (`fin.periods`) right after the last annual period and end
before that year's last month (a full year is an annual period). Its figures are labelled
`UNAUDITED` wherever they show and are never annualised: base figures and growth use the audited
years only.
"""

import re
from dataclasses import dataclass
from datetime import date

from fin.extract.periods import MONTHS, YEAR_LABEL
from fin.periods import Calendar, month_end, shift

UNAUDITED = "unaudited management accounts"
STUB = re.compile(r"^(" + YEAR_LABEL + r")-YTD-([A-Z]{3})$")
ABBREVIATIONS = {number: name.upper() for name, number in MONTHS.items() if len(name) == 3}


@dataclass(frozen=True)
class Stub:
    name: str
    start: date
    end: date


def parse_stub(text: str, periods: list[str], cal: Calendar) -> Stub:
    """'FY27-YTD-SEP' -> Stub('FY27-YTD-SEP', 2026-04-01, 2026-09-30) with April years. Raises
    ValueError unless it names a month before the year's last, in the year of the company's
    calendar `cal` right after the last of `periods` (annual periods, sorted). The month is the
    last one of that name in the year (`FY24-YTD-FEB` of a year from January 2023 to March 2024
    ends in February 2024)."""
    match = STUB.match(text.strip().upper())
    month = None
    if match:
        month = next((n for n, name in ABBREVIATIONS.items() if name == match[2]), None)
    if match is None or month is None:
        raise ValueError(
            f"{text!r} is not a stub period; name it by its fiscal year and end month, e.g. "
            "FY27-YTD-SEP"
        )
    last = cal.by_label.get(periods[-1])
    year = next((y for y in cal.years if last and y.ordinal == last.ordinal + 1), None)
    if year is None or year.period != match[1]:
        after = year.period if year else "none"
        raise ValueError(
            f"the stub {match[0]} must be in the fiscal year right after the last annual period "
            f"{periods[-1]} ({after})"
        )
    ends = [month_end(shift(year.start, n)) for n in range(year.months)]
    end = max(d for d in ends if d.month == month)
    if end >= year.end:
        raise ValueError(
            f"the stub {match[0]} ends on the fiscal year's last month: that is the annual "
            f"period {year.period}; give it in --periods"
        )
    return Stub(match[0], year.start, end)

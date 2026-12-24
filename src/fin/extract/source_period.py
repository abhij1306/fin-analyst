"""The dates of a source export and the period its header lines give (`fin.extract.ledger`)."""

import re
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from fin.extract.profiles import Profile
from fin.periods import month_end
from fin.unread import note

FIRST_MONTH = 4


def _strptime(text: str, form: str) -> date | None:
    try:
        return datetime.strptime(text, form).date()
    except ValueError:
        return None


def parse_date(value: Any, profile: Profile, where: str = "") -> date | None:
    """A date cell (an Excel date, or text in one of the profile's date formats), else None. When
    two of the formats read the text as different dates, the first format's (noted)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    read = [(form, day) for form in profile.date_format if (day := _strptime(text, form))]
    if len({day for _, day in read}) > 1:
        (f1, d1), (f2, d2) = read[0], next(r for r in read if r[1] != read[0][1])
        note(
            where,
            "date_ambiguous",
            f"{where + ': ' if where else ''}the date {text!r} reads as {d1} with {f1} and as {d2} "
            f"with {f2} (profile {profile.name}); loaded as {d1}. To read it otherwise, list one "
            "format for this export in a new profile (fin profile propose)",
            text,
        )
    return read[0][1] if read else None


def cell_text(value: Any) -> str:
    """A cell as text for header-line patterns: an integer as digits, a float with two decimals
    (an opening balance), anything else with spaces collapsed; '' for blank."""
    if value is None or isinstance(value, bool):
        return "" if value is None else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.2f}"
    return " ".join(str(value).split())


def period_in(lines: Sequence[str], profile: Profile) -> tuple[date, date] | None:
    """The period the header lines name ("1-Apr-2024 to 31-Mar-2025"): in one line, else over
    several ("Start Date : 1 Apr 2024", then "End Date : 31 Mar 2025"). Dates inside a year named
    first are the period ("FY 2024-25", then "as on 30-Sep-2024")."""
    pattern = profile.period
    if pattern is None:
        return None
    texts = (*lines, " ".join(lines))
    matches = (m for text in texts for m in pattern.finditer(text))
    read = ((m, p) for m in matches if (p := _dates(m, profile)))
    first = next(read, None)
    if first is None:
        return None
    match, (start, end) = first
    if not match.groupdict().get("year") or match.groupdict().get("month"):
        return start, end
    dated = (p for m, p in read if not m.groupdict().get("year"))
    return next((p for p in dated if start <= p[0] and p[1] <= end), (start, end))


def _dates(match: re.Match[str], profile: Profile) -> tuple[date, date] | None:
    """The dates of a period match: `start` and `end`; one `date` (its month's end when the format
    has no day), given as both; or the `year` from April, all of it, its `half` or its `month`."""
    found = {k: v for k, v in match.groupdict().items() if v}
    if "year" in found:
        return _in_year(found)
    if "date" in found:
        day = parse_date(found["date"], profile)
        with_day = (form for form in profile.date_format if "%d" in form)
        if day is not None and not any(_strptime(found["date"].strip(), f) for f in with_day):
            day = month_end(day)
        return (day, day) if day is not None else None
    start, end = (parse_date(found.get(g), profile) for g in ("start", "end"))
    return (start, end) if start is not None and end is not None else None


def _in_year(found: dict[str, str]) -> tuple[date, date] | None:
    """The dates of a year as Indian returns and reports print it ("2024-25": from April)."""
    year = int(found["year"]) + (2000 if len(found["year"]) == 2 else 0)
    if "month" in found:
        day = _strptime(f"{found['month'][:3]} {year}", "%b %Y")
        if day is None:
            return None
        day = day.replace(year=year + (day.month < FIRST_MONTH))
        return day, month_end(day)
    first, middle, last = date(year, 4, 1), date(year, 9, 30), date(year + 1, 3, 31)
    halves = {"H1": (first, middle), "H2": (date(year, 10, 1), last)}
    return halves.get(found.get("half", "").upper(), (first, last))

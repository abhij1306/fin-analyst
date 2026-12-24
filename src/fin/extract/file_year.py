"""A file whose name states another year than its content (`TrialBal_22-23.xlsx` holding the year to
March 2024). The content decides the period; the name is only compared with it, and said."""

import re
from datetime import date

from fin.periods import shift

_PAIR = re.compile(
    r"(?:(?<!\d)(?<!\d[-/.])(?:20)?(?P<a>\d\d)\s?[-_/]\s?|(?<![a-z])fy\s?(?P<b>\d\d))"
    r"(?:20)?(?P<end>\d\d)(?!\d|[-/.]\d)",
    re.IGNORECASE,
)
_ENDING = re.compile(r"(?<![a-z])fy\s?[-_']?\s?(?:20)?(\d\d)(?!\d|\s?[-_/]\s?\d)", re.IGNORECASE)
_ASSESSMENT = re.compile(r"(?<![a-z])a\.?y\.?\s?[-_]?\s?[\d\s_/-]+", re.IGNORECASE)


def years_named(name: str) -> set[int]:
    """The years a file name states, each by the calendar year it ends in: `22-23`, `2022-23`,
    `FY2223` and `FY23` are 2023. An assessment year is another year than the one it taxes."""
    text = _ASSESSMENT.sub(" ", name)
    pairs = {
        2000 + int(m["end"])
        for m in _PAIR.finditer(text)
        if int(m["end"]) == int(m["a"] or m["b"]) + 1
    }
    return pairs | {2000 + int(y) for y in _ENDING.findall(text)}


def another_year(
    name: str, covers: tuple[date, date], period: str | None, start_month: int
) -> str | None:
    """The line to show when no year the name states has a day of the dates the content covers."""
    named = years_named(name)
    for year in named:
        first = date(year if start_month == 1 else year - 1, start_month, 1)
        if covers[0] < shift(first, 12) and first <= covers[1]:
            return None
    if not named:
        return None
    said = ", ".join(f"FY{y % 100:02}" for y in sorted(named))
    return (
        f"its name says {said}, its content is {period or 'another year'}: loaded as its content; "
        f"{said} may be missing, ask the company for it"
    )

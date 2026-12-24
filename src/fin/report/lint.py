"""The report narrative: lint (E602, E972), references and sections.

Claude writes the narrative (`reports/<company>/<scope>/narrative.md`); it never types a number.
Every number is a reference that the report replaces with a value from the company database:

    {{metric:<metric>:<period>}}   e.g. {{metric:ebitda_margin:FY25}}      -> 18.0%
    {{fact:<account>:<period>}}    e.g. {{fact:revenue:FY25}}              -> ₹123.45 Cr
    {{figure:<name>:<period>}}     e.g. {{figure:adjusted_ebitda:FY25}}    -> ₹24.10 Cr
                                   (a diligence engagement's figure)

A period is a fiscal year (`FY25`) or a part of one: `FY26-Q1`..`FY26-Q4`, `FY26-H1`, `FY26-H2`,
`FY26-9M`; a figure's may be a stub named by its end month (`FY26-YTD-AUG`).

The lint rule is strict: after removing HTML comments, references, tokens (CUST-0001: a name,
not a number), numbered names (Plant 2, Note 16: `NUMBERED_NAME`) and period labels written as
above (`FY25`, `FY26-Q1`), any digit left on a line is a hand-typed number (E602). That includes
ordered-list markers ("1."), percentages, years such as 2025 and digits inside words. A line
with valuation, investment-rating or buy/don't-buy language is E972.
"""

import re

from fin.audit.errors import NarrativeHasTypedNumbers, NarrativeJudges
from fin.extract.periods import PERIOD, STUB_LABEL

REFERENCE = re.compile(r"\{\{(metric|fact):([a-z][a-z0-9_]*):(" + PERIOD + r")\}\}")
FIGURE = re.compile(r"\{\{(figure):([a-z][a-z0-9_]*):(" + PERIOD + "|" + STUB_LABEL + r")\}\}")
FISCAL_YEAR = re.compile(r"\b" + PERIOD + r"\b")
DIGIT = re.compile(r"\d")
TOKEN = r"\b(?:CUST|VEND|USER|EMP|ECODE|ACCT|GROUP)-\d+\b"  # noqa: S105
NUMBERED_NAME = (
    r"\b(?:Plant|Unit|Factory|Phase|Block|Building|Shed|Line|Note|Schedule|Annexure|Section|Clause"
    r"|Form) \d{1,3}[A-Z]?\b(?![.,]?\d|\s*%)"
)
FDD_ALLOWED = re.compile(FIGURE.pattern + "|" + TOKEN + "|" + NUMBERED_NAME)
ALLOWED = re.compile(REFERENCE.pattern + "|" + FDD_ALLOWED.pattern)
HEADING = re.compile(r"^## (.+)$")


def references(text: str) -> set[tuple[str, str, str]]:
    """The metric and fact references in `text` outside HTML comments, as (kind, name, period)."""
    found = (match.groups() for match in REFERENCE.finditer(strip_comments(text)))
    return {(kind, name, period) for kind, name, period in found}


def strip_comments(text: str) -> str:
    """Remove HTML comments, keeping their line breaks so line numbers stay the same."""
    parts = []
    start = 0
    while (opening := text.find("<!--", start)) != -1:
        closing = text.find("-->", opening + 4)
        if closing == -1:
            break
        parts.append(text[start:opening])
        parts.append("\n" * text.count("\n", opening, closing + 3))
        start = closing + 3
    parts.append(text[start:])
    return "".join(parts)


def typed_number_lines(text: str, pattern: re.Pattern[str] = ALLOWED) -> list[tuple[int, str]]:
    """(line number, line) for every line with a digit outside references (of `pattern`) and FYnn
    labels."""
    found = []
    for number, line in enumerate(strip_comments(text).splitlines(), start=1):
        if DIGIT.search(FISCAL_YEAR.sub("", pattern.sub("", line))):
            found.append((number, line.strip()))
    return found


JUDGING = re.compile(
    r"(?<!actuarial )(?<!inventory )(?<!stock )\bvaluations?\b"
    r"|\b(?:enterprise|equity|purchase|intrinsic|fair market) value\b|\bvalued at\b"
    r"|\b(?:over|under|fairly )valued\b|\bev\s*/\s*ebitda\b|\bp\s*/\s*e\b"
    r"|\b(?:ebitda|earnings|revenue|valuation) multiples?\b|\bprice[- ]to[- ]earnings\b"
    r"|\b(?:investment|stock|equity|buy|sell|hold) (?:rating|recommendation)s?\b"
    r"|\binvestment grade\b"
    r"|\b(?:good|bad|attractive|unattractive|sound|poor|strong|weak|compelling) investment\b"
    r"|\bworth (?:buying|acquiring|investing|paying)\b"
    r"|\b(?:should|shouldn't|should not|do not|don't|must not) (?:buy|acquire|invest)\b"
    r"|\bproceed with the (?:deal|transaction|acquisition|investment)\b|\bbuy\b(?!-back)"
    r"|\b(?:recommend|suggest|advise|favour|favor) (?:buying|acquiring|investing|purchasing)\b",
    re.IGNORECASE,
)


def phrase(text: str) -> str:
    """The phrase of `text` that the judging rule matched ('' when none)."""
    found = JUDGING.search(text)
    return found.group(0) if found else ""


def judging_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) for every line of `text` (comments removed) with valuation,
    investment-rating or buy/don't-buy language."""
    return [
        (number, line.strip())
        for number, line in enumerate(strip_comments(text).splitlines(), start=1)
        if JUDGING.search(line)
    ]


def lint(text: str, name: str) -> None:
    """Refuse the narrative `name`: E602 listing every line with a hand-typed number, E972 every
    line with valuation, investment-rating or buy/don't-buy language."""
    typed = typed_number_lines(text)
    if typed:
        listing = "\n".join(f"  line {number}: {line}" for number, line in typed)
        raise NarrativeHasTypedNumbers(
            f"{name} has hand-typed numbers on {len(typed)} line(s); write each number as a "
            "reference such as {{metric:ebitda_margin:FY25}}, {{fact:revenue:FY25}} or "
            "{{figure:adjusted_ebitda:FY25}}:\n" + listing
        )
    lines = judging_lines(text)
    if lines:
        listing = "\n".join(
            f"  line {number}: {line} (matched: '{phrase(line)}')" for number, line in lines
        )
        raise NarrativeJudges(
            f"{name} has valuation, investment-rating or buy/don't-buy language on {len(lines)} "
            "line(s); the report states findings, severity, implications and deal "
            "considerations, never a value, a rating or whether to buy:\n" + listing
        )


def split_sections(text: str) -> list[tuple[str, str]]:
    """The narrative's (title, text) at its `## <title>` headings, in order; a title written twice
    is one section. Text before the first heading is dropped."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            current = found.setdefault(heading.group(1).rstrip(), [])
        elif current is not None:
            current.append(line)
    return [(title, "\n".join(lines).strip()) for title, lines in found.items()]

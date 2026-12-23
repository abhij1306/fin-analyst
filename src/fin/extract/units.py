"""Units of money and printed figures, shared by the Excel, PDF and reading extractors and by
ingest and verify. Values are stored in rupees; the unit as written is kept in
`raw_values.raw_unit`."""

import re
from decimal import ROUND_HALF_UP, Decimal

RUPEES_PER_UNIT = {
    "rupees": Decimal(1),
    "hundred": Decimal(100),
    "thousand": Decimal(1_000),
    "lakh": Decimal(100_000),
    "lac": Decimal(100_000),
    "million": Decimal(1_000_000),
    "crore": Decimal(10_000_000),
}
_UNIT = re.compile(
    r"(?:\binr?\s+|\bindian\s+rupees?\s+|₹\s*|\brs\.?\s*)"
    r"(rupees|(?:hundred|thousand|lakh|lac|million|crore)s?|crs?|mn|['’‘]?000s?)\b",
    re.I,
)
_SHORT = {"cr": "crore", "mn": "million", "000": "thousand", "rupee": "rupees"}
_IN_RUPEES = re.compile(
    r"\bin\s+inr\b|\b(?:amounts?|figures?)\s+(?:are\s+)?in\s+(?:₹|rs\b|indian\s+rupees\b)"
    r"|^\W*in\s+(?:₹|rs)\W*$",
    re.I,
)
_CURRENCY_SIGN = re.compile(r"\bus\s*\$|[$€£¥]", re.I)
_WORD = re.compile(r"[a-z]+", re.I)
_CURRENCY_WORDS = frozenset(
    {"usd", "eur", "gbp", "aed", "sgd", "aud", "cad", "chf", "jpy", "cny", "dollar", "dollars",
     "euro", "euros"}
)  # fmt: skip
_PAISE = Decimal("0.01")

NIL = ("-", "–", "—", "nil")
_SIDE = re.compile(r"(dr|cr)\.?$", re.I)
_RUPEE_SIGN = re.compile(r"^([-(]?)\s*(?:₹|rs\.?|inr)\s*", re.I)
_FIGURE = re.compile(r"^([({])?\s*(?:(-)\s*)?([\d,]*\d(?:\.\d+)?|\.\d+)\s*(\))?$")


def unit_in(text: str) -> str | None:
    """The unit named in `text` ("lakh", "crore", ...), or None. "in INR", "Amount in Rs." and "(in
    ₹)" with no unit word after it are rupees."""
    match = _UNIT.search(text)
    if match is None:
        return "rupees" if _IN_RUPEES.search(text) else None
    word = match.group(1).lower().strip("s'’‘")
    return _SHORT.get(word, word)


def other_currency(text: str) -> str | None:
    """The currency other than rupees a unit line names ("USD", "$", "euros"), or None. fin stores
    rupees and never converts, so such a line is not a unit fin can read."""
    words = (m for m in _WORD.finditer(text) if m.group(0).lower() in _CURRENCY_WORDS)
    found = [m for m in (next(words, None), _CURRENCY_SIGN.search(text)) if m is not None]
    if not found:
        return None
    return min(found, key=lambda m: m.start()).group(0).upper()


def rupees_per_unit(unit: str) -> int:
    """Rupees in one `unit`: 'lakh' -> 100000."""
    return int(RUPEES_PER_UNIT[unit])


def to_rupees(value: Decimal, unit: str | int) -> Decimal:
    """`value` in document units as rupees, rounded half up to the paisa (DECIMAL(20,2)). `unit`
    is a unit name ("lakh") or rupees per unit (100000). The one place figures become rupees."""
    per_unit = RUPEES_PER_UNIT[unit] if isinstance(unit, str) else Decimal(unit)
    return (value * per_unit).quantize(_PAISE, rounding=ROUND_HALF_UP)


def is_nil(text: str) -> bool:
    """True for a figure printed as nil: '-', '–', '—' or 'nil'."""
    return text.strip().lower() in NIL


def parse_figure(text: str) -> Decimal | None:
    """A figure as printed -> Decimal in document units: '1,234.56' -> 1234.56, '(56.67)' and
    '-56.67' -> -56.67, '.82' -> 0.82, a dash or 'nil' -> 0. None when `text` is not a figure."""
    text = text.strip()
    if is_nil(text):
        return Decimal(0)
    match = _FIGURE.match(text)
    if match is None:
        return None
    opening, minus, digits, closing = match.groups()
    if bool(opening) != bool(closing):
        return None
    value = Decimal(digits.replace(",", ""))
    return -value if (opening and closing) or minus else value


def source_figure(text: str) -> tuple[Decimal, str] | None:
    """An amount as a ledger, register or bank export prints it: (`parse_figure` of it, its side
    'dr', 'cr' or ''). Beyond a statement's figures it may start with ₹, Rs or INR, end with a
    minus ("300.00-") or end with Dr or Cr. Not for statements, where "Cr" is crore."""
    text = text.strip()
    match = _SIDE.search(text)
    side = match.group(1).lower() if match else ""
    text = _RUPEE_SIGN.sub(r"\1", text[: match.start()].strip() if match else text)
    if len(text) > 1 and text.endswith("-"):
        text = f"-{text[:-1].strip()}"
    figure = parse_figure(text)
    return None if figure is None else (figure, side)

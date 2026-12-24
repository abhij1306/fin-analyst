"""The bank a statement's own lines name (`fin.diligence.bank`): several banks print one layout; and
whether a profile maps its two sides the other way round."""

import re

from fin.extract.header_names import forms, header_names
from fin.extract.profiles import Profile

NO_BANK = "Bank not stated"
BANK_NAME = re.compile(
    r"(?P<value>(?:[A-Z&][\w&.'-]*\s+){1,4}(?:Bank|BANK)(?:\s+(?:of|OF)\s+[A-Z]\w+)?"
    r"|(?:Bank|BANK)\s+(?:of|OF)\s+[A-Z]\w+)\b"
    r"(?i:(?!\s+(?:statement|account|a/c|book|balance|charges|reconciliation)\b))"
)
LISTED_BANK = re.compile(
    r"(?P<value>(?:HDFC|ICICI|Axis|Kotak(?: Mahindra)?|Yes|IDFC(?: First)?|IndusInd|Federal|Canara"
    r"|Union|Indian|Punjab National|RBL|IDBI|Bandhan|Karnataka|Karur Vysya|South Indian|City Union"
    r"|DBS|HSBC|Citi|Standard Chartered|Deutsche|State|Central|UCO|DCB)"
    r"\s+Bank(?:\s+of\s+India)?)\b",
    re.IGNORECASE,
)


def bank_named(lines: list[str], profile: Profile) -> str:
    """The bank the lines name at their start ("Example Bank - Statement of account"), unless it
    is the profile's (by name or initials: SBI) or they name none; `NO_BANK` when neither does."""
    known = profile.bank.casefold()
    if known and any(known in line.casefold() for line in lines):
        return profile.bank
    said = (LISTED_BANK.match(line) or BANK_NAME.match(line) for line in lines)
    named = next((m["value"] for m in said if m), None)
    initials = "".join(w[0] for w in (named or "").split() if w.lower() not in ("of", "the"))
    if named is None or initials.casefold() == known:
        return profile.bank or NO_BANK
    return named


def crossed(profile: Profile) -> bool:
    """Whether the profile reads a header fin knows as the other side (a deposit column as the
    debit): its statement would tie as an amount owed too, so it is left not tying."""
    names, other = header_names()["bank"], {"debit": "credit", "credit": "debit"}
    return any(
        form in names[other[f]]
        for h, f in profile.columns.items()
        if f in other
        for form in forms(h)
    )

"""The headers fin knows for each field (`templates/header_names.toml`), in the plain form `plain`
gives a header ("Vch No." is "vch no", "PurchaseID" is "purchase id", "GST %" is "gst pct").

The list is best first: a field takes the first of its names that a header has, and a header is used
once, by the field listed first. A new name for a known field is one word there, not a new
parser."""

import re
import tomllib
from functools import lru_cache

from fin.extract.profiles import PROFILES_DIR

LEFT_OUT = {"inr", "rs", "rupees"}
NAMES = PROFILES_DIR.parent / "header_names.toml"


def plain(header: str) -> str:
    """A header in the form the names are listed in: words in lower case, camel case split."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", header).replace("%", " pct ")
    return " ".join(re.sub(r"[\W_]+", " ", text).split()).casefold()


def forms(header: str) -> list[str]:
    """The plain forms a header is looked up in: its own, and without a currency word ("(INR)")."""
    words = plain(header)
    return [words, " ".join(w for w in words.split() if w not in LEFT_OUT)]


@lru_cache(maxsize=1)
def header_names() -> dict[str, dict[str, list[str]]]:
    """kind (or register part, or GST return) -> field -> its known headers, best first."""
    return tomllib.loads(NAMES.read_text(encoding="utf-8"))

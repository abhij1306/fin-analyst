"""A mapping proposal whose values are not text is refused with E304 and leaves the pending
items."""

from pathlib import Path
from typing import Any

import pytest

from fin.audit.errors import InvalidMapping
from fin.audit.logger import Run
from fin.db.schema import ensure_database
from fin.map.dictionary import load_seed
from fin.map.review import propose, read_pending, save_pending
from fin.paths import company_db_path, dictionary_db_path

PENDING: Any = {
    "company": "bluepeak",
    "items": [
        {"id": 1, "label": "Trade receivables", "statement": "balance_sheet", "section": "assets"}
    ],
}
GOOD = {
    "label": "Trade receivables",
    "account": "trade_receivables",
    "confidence": 0.9,
    "reason": "x",
}


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with the seeded dictionary and bluepeak's pending item."""
    root = tmp_path_factory.mktemp("review")
    ensure_database(dictionary_db_path(root), "dictionary")
    load_seed(root, Run("init", {}, root))
    ensure_database(company_db_path(root, "bluepeak"), "company")
    save_pending(root, "bluepeak", PENDING)
    return root


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("label", None),
        ("account", ["trade_receivables"]),
        ("reason", None),
        ("statement", ["balance_sheet"]),
        ("section", None),
    ],
)
def test_a_proposal_value_that_is_not_text_is_e304(root: Path, field: str, value: Any) -> None:
    with pytest.raises(InvalidMapping) as caught:
        propose(Run("map propose", {}, root), "bluepeak", [{**GOOD, field: value}])
    assert str(caught.value) == f"E304: proposal 1: {field!r} must be text"
    assert read_pending(root, "bluepeak")["items"] == PENDING["items"]

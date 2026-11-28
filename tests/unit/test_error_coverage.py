"""Every error class is exercised by a behaviour test: some test outside the error-table tests names
its code or expects it in `pytest.raises`. The table tests (test_errors.py, test_errors_doc.py)
compare constants only, so a class no command ever raises passes them (gaps.md, finding 11)."""

import re
from pathlib import Path

from fin.audit.errors import FinError

TESTS = Path(__file__).parent.parent
TABLE_TESTS = {"test_errors.py", "test_errors_doc.py", Path(__file__).name}


def every_error_class(base: type[FinError] = FinError) -> list[type[FinError]]:
    found = []
    for sub in base.__subclasses__():
        found += [sub, *every_error_class(sub)]
    return found


def test_every_error_class_is_raised_by_some_behaviour_test() -> None:
    text = "\n".join(
        p.read_text(encoding="utf-8") for p in TESTS.rglob("*.py") if p.name not in TABLE_TESTS
    )
    untested = sorted(
        f"{cls.code} {cls.__name__}"
        for cls in every_error_class()
        if cls.code not in text and not re.search(rf"raises\(\s*(\w+\.)?{cls.__name__}\b", text)
    )

    assert untested == []

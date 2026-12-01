"""The databook layout and the display unit (SPEC-06) on a synthetic company: the layout matches
the checked-in table and no Python or template code divides a stored value (the unit on every
output: test_ui_databook.py)."""

import re
from pathlib import Path

import pytest

from fin.config import DEFAULT_CONFIG_TOML
from fin.databook import databook, format_databook
from fin.display import display_settings
from fin.statements import statement_rows
from tests.statements_fixtures import make_statements_root

EXPECTED = Path(__file__).parents[1] / "fixtures" / "databook" / "acme.txt"
SRC = Path(__file__).parents[2] / "src" / "fin"
LAKHS = (
    DEFAULT_CONFIG_TOML.replace('unit = "millions"', 'unit = "lakhs"')
    .replace("decimals = 1", "decimals = 2")
    .replace('unit_label = "INR Mn"', 'unit_label = "INR lakh"')
)

PY_DIVISION = re.compile(
    r"/\s*\(?\s*[\w.\[\]\"']*(?:per_unit|PER_UNIT|DISPLAY_UNITS|rupees_per)"
    r"|/\s*\(?\s*(?:Decimal\(\s*[\"']?)?"
    r"(?:1_?000|10_?000|100_?000|1_?000_?000|10_?000_?000|1e[3-9])\b"
)
TEMPLATE_EXPRESSION = re.compile(r"\{[{%].*?[}%]\}", re.DOTALL)
QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
LOADING = ("extract", "ingest.py", "review_confirm.py")


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_statements_root(tmp_path_factory.mktemp("databook"))


def test_the_databook_layout_matches_the_expected_table(root: Path) -> None:
    display = display_settings(root, "acme")
    rows = statement_rows(root, "acme", display=display)

    text = format_databook("acme", databook(rows, display, ("of_revenue", "yoy")))

    assert text + "\n" == EXPECTED.read_text(encoding="utf-8")


def _template_divisions(text: str) -> list[str]:
    """The template expressions with a division outside their quoted strings."""
    return [
        m.group() for m in TEMPLATE_EXPRESSION.finditer(text) if "/" in QUOTED.sub("", m.group())
    ]


def test_no_python_or_template_code_divides_a_stored_value() -> None:
    assert PY_DIVISION.search("value / RUPEES_PER_UNIT[unit]")
    assert PY_DIVISION.search('value / Decimal("100000")')
    assert PY_DIVISION.search("value / 1_000_000")
    assert _template_divisions("{{ row.value / 100000 }}")
    assert not _template_divisions('{{ act("x", ask="backed up to backups/ first") }}')
    found = [
        f"{path.relative_to(SRC)}:{n}: {line.strip()}"
        for path in SRC.rglob("*.py")
        if not any(part in LOADING for part in path.relative_to(SRC).parts)
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if PY_DIVISION.search(line) and not line.lstrip().startswith("#")
    ]
    found += [
        f"{path.relative_to(SRC)}: {expression}"
        for path in SRC.rglob("*.html")
        for expression in _template_divisions(path.read_text(encoding="utf-8"))
    ]
    assert found == []

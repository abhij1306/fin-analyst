"""The narrative lint (E602): any digit outside a reference or an FYnn label is a typed number."""

import pytest

from fin.audit.errors import NarrativeHasTypedNumbers
from fin.report.lint import lint, split_sections, strip_comments, typed_number_lines

PLANTED = """\
## Growth

Revenue was {{fact:revenue:FY25}} in FY25.
Revenue grew 12% in FY25.

## Observations

<!-- Comments may hold digits: 2024-25, 18% -->
1. Receivable days rose.
- Debt was {{metric:debt_to_equity:FY25}} of equity, up from 0.4 in FY2024.
"""


def test_planted_numbers_raise_e602_listing_each_line() -> None:
    with pytest.raises(NarrativeHasTypedNumbers) as raised:
        lint(PLANTED, "reports/kestrel/standalone/narrative.md")
    assert str(raised.value) == (
        "E602: reports/kestrel/standalone/narrative.md has hand-typed numbers on 3 line(s); "
        "write each number as a reference such as {{metric:ebitda_margin:FY25}}, "
        "{{fact:revenue:FY25}} or {{figure:adjusted_ebitda:FY25}}:\n"
        "  line 4: Revenue grew 12% in FY25.\n"
        "  line 9: 1. Receivable days rose.\n"
        "  line 10: - Debt was {{metric:debt_to_equity:FY25}} of equity, up from 0.4 in FY2024."
    )


def test_references_fiscal_years_and_comments_pass() -> None:
    text = (
        "<!--\nYears: FY23, FY24\n-->\n## Profitability\n\n"
        "EBITDA margin was {{metric:ebitda_margin:FY23}} in FY23 and "
        "{{metric:ebitda_margin:FY25}} in FY25.\n"
    )
    lint(text, "narrative.md")
    assert typed_number_lines(text) == []


def test_quarter_and_half_year_periods_pass() -> None:
    text = (
        "## Latest quarters\n\nRevenue was {{metric:revenue:FY26-Q1}} in FY26-Q1, and "
        "{{metric:pat:FY26-H1}} in FY26-H1 and FY26-9M.\n"
    )
    assert typed_number_lines(text) == []


def test_a_numbered_name_is_not_a_typed_number() -> None:
    assert typed_number_lines("Plant 2 is leased from a director; see Note 16.\n") == []


@pytest.mark.parametrize(
    "line",
    [
        "Plant 2 grew 12%.",
        "Unit 2.5 is not a name.",
        "Plant 85% utilised.",
        "Revenue was ₹ one hundred and 5 crores.",
        "Revenue rose in FY26-Q5.",
        "{{metric:ebitda_margin:2025}}",
        "{{metric:ebitda_margin:FY25}}0",
        "In FY2025 revenue rose.",
        "Q3 revenue rose.",
        "Revenue rose by ٥ percent.",
    ],
)
def test_other_digits_are_typed_numbers(line: str) -> None:
    assert typed_number_lines(f"## Growth\n{line}\n") == [(2, line)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a <!-- 12 --> b", "a  b"),
        ("a <!--\n12\n--> b <!-- 3 --> c", "a \n\n b  c"),
        ("<!---->x", "x"),
        ("<!-->x", "<!-->x"),
        ("a <!-- unclosed 5", "a <!-- unclosed 5"),
    ],
)
def test_strip_comments_keeps_line_breaks(text: str, expected: str) -> None:
    assert strip_comments(text) == expected


def test_heading_with_trailing_spaces_gives_the_same_title() -> None:
    text = "## Growth   \nbody\n## Other \t\nx\n"
    assert split_sections(text) == [("Growth", "body"), ("Other", "x")]

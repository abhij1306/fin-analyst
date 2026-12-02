from decimal import Decimal
from pathlib import Path

import pytest

from fin.audit.errors import FinError
from fin.config import (
    DEFAULT_CONFIG_TOML,
    Config,
    Display,
    load_config,
    set_parser,
    write_default_config,
)

WITHOUT_PDF = DEFAULT_CONFIG_TOML[: DEFAULT_CONFIG_TOML.index("\n\n[pdf]")] + "\n"


def test_no_add_on_by_default(tmp_path: Path) -> None:
    write_default_config(tmp_path)
    assert load_config(tmp_path).pdf_parser == "none"


def test_a_config_without_the_pdf_table_is_e002(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(WITHOUT_PDF, encoding="utf-8")
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert str(caught.value) == f"E002: {path} is invalid: the file is missing pdf"


def test_set_parser_changes_only_that_line(tmp_path: Path) -> None:
    write_default_config(tmp_path)

    set_parser(tmp_path, "liteparse")

    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert text == DEFAULT_CONFIG_TOML.replace('parser = "none"', 'parser = "liteparse"')
    assert load_config(tmp_path).pdf_parser == "liteparse"


@pytest.mark.parametrize(
    ("written", "result"),
    [
        ('  parser = "none"', '  parser = "docling"'),
        ("\"parser\" = 'none'", 'parser = "docling"'),
        ('parser="none" # off', 'parser = "docling" # off'),
    ],
)
def test_set_parser_edits_the_pdf_table_however_it_is_written(
    tmp_path: Path, written: str, result: str
) -> None:
    write_default_config(tmp_path)
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML.replace('parser = "none"', written), encoding="utf-8")

    set_parser(tmp_path, "docling")

    assert path.read_text(encoding="utf-8") == DEFAULT_CONFIG_TOML.replace(
        'parser = "none"', result
    )
    assert load_config(tmp_path).pdf_parser == "docling"


def test_set_parser_refuses_a_table_it_cannot_edit_and_keeps_the_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    first = WITHOUT_PDF.index("[display]")
    inline = WITHOUT_PDF[:first] + 'pdf = { parser = "none" }\n\n' + WITHOUT_PDF[first:]
    path.write_text(inline, encoding="utf-8")
    assert load_config(tmp_path).pdf_parser == "none"

    with pytest.raises(FinError) as caught:
        set_parser(tmp_path, "docling")

    assert caught.value.code == "E002"
    assert path.read_text(encoding="utf-8") == inline
    assert not list(tmp_path.glob("*.tmp"))


def test_set_parser_refuses_an_unknown_parser(tmp_path: Path) -> None:
    write_default_config(tmp_path)
    with pytest.raises(FinError) as caught:
        set_parser(tmp_path, "tesseract")
    assert caught.value.code == "E002"


@pytest.mark.parametrize(
    ("written", "problem"),
    [
        ("docling = true", "[pdf] is missing parser"),
        ('parser = "ocr"', "pdf.parser = 'ocr'; expected one of none, docling, liteparse"),
    ],
)
def test_the_pdf_table_is_checked(tmp_path: Path, written: str, problem: str) -> None:
    (tmp_path / "config.toml").write_text(
        DEFAULT_CONFIG_TOML.replace('parser = "none"', written), encoding="utf-8"
    )
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert caught.value.code == "E002"
    assert problem in caught.value.message


def test_default_config_round_trips(tmp_path: Path) -> None:
    assert write_default_config(tmp_path) is True
    assert load_config(tmp_path) == Config(
        display=Display("millions", 1, "brackets", "INR Mn"),
        default_scope="standalone",
        fiscal_year_start_month=4,
        query_threshold=Decimal("100000.00"),
        archive_limit_mb=2048,
    )


def test_values_come_from_the_file(tmp_path: Path) -> None:
    edited = DEFAULT_CONFIG_TOML.replace('unit = "millions"', 'unit = "lakhs"')
    (tmp_path / "config.toml").write_text(edited, encoding="utf-8")
    config = load_config(tmp_path)
    assert config.display.unit == "lakhs"
    assert config.display.unit_label == "INR Mn"


def test_diligence_values_come_from_the_file(tmp_path: Path) -> None:
    edited = DEFAULT_CONFIG_TOML.replace("query_threshold = 100000.00", "query_threshold = 250000")
    (tmp_path / "config.toml").write_text(edited, encoding="utf-8")
    assert load_config(tmp_path).query_threshold == Decimal("250000")


HINT = (
    "standing choices such as tolerances, categories, the FDD assumptions and the forensic tests' "
    "thresholds are playbook rules: see them with `fin playbook list`"
)


@pytest.mark.parametrize(
    ("old", "new", "where", "key"),
    [
        ("[dataroom]", "[tolerances]\nsubtotal = 1\n\n[dataroom]", "the file", "tolerances"),
        ("[dataroom]", "[fdd]\nbasic_share = 0.4\n\n[dataroom]", "the file", "fdd"),
        ("[dataroom]", "[forensic]\nround_unit = 1000\n\n[dataroom]", "the file", "forensic"),
        ("query_threshold = 100000.00", 'query_threshold = 1\nadjustment_categories = ["x"]',
         "[diligence]", "adjustment_categories"),
    ],
)  # fmt: skip
def test_a_standing_choice_written_in_config_is_refused_naming_the_playbook(
    tmp_path: Path, old: str, new: str, where: str, key: str
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML.replace(old, new), encoding="utf-8")

    with pytest.raises(FinError) as caught:
        load_config(tmp_path)

    assert str(caught.value) == f"E002: {path} is invalid: {where} has unknown key(s) {key}; {HINT}"


def test_a_config_without_the_diligence_table_is_e002(tmp_path: Path) -> None:
    start = DEFAULT_CONFIG_TOML.index("[diligence]")
    end = DEFAULT_CONFIG_TOML.index("[dataroom]")
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML[:start] + DEFAULT_CONFIG_TOML[end:], encoding="utf-8")
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert str(caught.value) == f"E002: {path} is invalid: the file is missing diligence"


def test_write_default_never_overwrites(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text("# mine\n", encoding="utf-8")
    assert write_default_config(tmp_path) is False
    assert (tmp_path / "config.toml").read_text(encoding="utf-8") == "# mine\n"


def test_missing_config_is_e001(tmp_path: Path) -> None:
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert str(caught.value) == (
        f"E001: {tmp_path / 'config.toml'} is missing; run `uv run fin init` to create it"
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        (
            'unit = "millions"',
            'unit = "billions"',
            "display.unit = 'billions'; expected one of rupees, thousands, lakhs, millions, crores",
        ),
        ("decimals = 1", "decimals = 5", "display.decimals = 5; expected a whole number, 0 to 4"),
        (
            'negatives = "brackets"',
            'negatives = "red"',
            "display.negatives = 'red'; expected one of minus, brackets",
        ),
        ('unit_label = "INR Mn"\n', "", "[display] is missing unit_label"),
        (
            '# [display.companies.acme]\n# unit = "lakhs"',
            '[display.companies.acme]\nunit = "lakh"',
            "display.companies.acme.unit = 'lakh'; expected one of rupees, thousands, lakhs, "
            "millions, crores",
        ),
        (
            'scope = "standalone"',
            'scope = "both"',
            "defaults.scope = 'both'; expected one of standalone, consolidated",
        ),
        (
            "fiscal_year_start_month = 4",
            "fiscal_year_start_month = 13",
            "defaults.fiscal_year_start_month = 13; expected an integer 1-12",
        ),
        (
            "archive_limit_mb = 2048",
            "archive_limit_mb = 0",
            "dataroom.archive_limit_mb = 0; expected whole megabytes, 1 to 1000000",
        ),
        ("archive_limit_mb = 2048\n", "", "[dataroom] is missing archive_limit_mb"),
        (
            "query_threshold = 100000.00",
            "query_threshold = -5",
            "diligence.query_threshold = -5; expected a number of rupees >= 0",
        ),
        (
            "query_threshold = 100000.00\n",
            "",
            "[diligence] is missing query_threshold",
        ),
    ],
)
def test_invalid_config_is_e002(tmp_path: Path, old: str, new: str, problem: str) -> None:
    assert old in DEFAULT_CONFIG_TOML
    path = tmp_path / "config.toml"
    path.write_text(DEFAULT_CONFIG_TOML.replace(old, new), encoding="utf-8")
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert str(caught.value) == f"E002: {path} is invalid: {problem}"


def test_unparseable_config_is_e002(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text("unit = \n", encoding="utf-8")
    with pytest.raises(FinError) as caught:
        load_config(tmp_path)
    assert caught.value.code == "E002"
    assert "is invalid: not valid TOML" in caught.value.message


def test_a_company_can_be_shown_in_its_own_unit(tmp_path: Path) -> None:
    edited = DEFAULT_CONFIG_TOML.replace(
        '# [display.companies.acme]\n# unit = "lakhs"',
        '[display.companies.acme]\nunit = "lakhs"\ndecimals = 2',
    )
    (tmp_path / "config.toml").write_text(edited, encoding="utf-8")
    config = load_config(tmp_path)
    assert config.display_for("acme") == Display("lakhs", 2, "brackets", "INR lakh")
    assert (
        config.display_for("other")
        == config.display
        == Display("millions", 1, "brackets", "INR Mn")
    )
    assert config.display.in_unit("crores") == Display("crores", 1, "brackets", "INR Cr")

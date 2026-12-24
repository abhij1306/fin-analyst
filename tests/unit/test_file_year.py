"""A file name that states another year than the content (fin.extract.file_year), and what a load
says of the file it takes the place of."""

import shutil
from datetime import date
from pathlib import Path

import pytest

from fin.config import load_config
from fin.diligence.sources import ingest_source
from fin.extract.file_year import another_year, years_named
from tests import recon_fixtures as rf
from tests.engagement_root import engagement_root
from tests.helpers import run


@pytest.mark.parametrize(
    ("name", "years"),
    [
        ("TB_22-23.xlsx", {2023}),
        ("DayBook FY2425.xlsx", {2025}),
        ("Sales FY24 upd.xlsx", {2024}),
        ("FAR 23-24 & 2024-25.xlsx", {2024, 2025}),
        ("26AS AY25-26.xlsx", set()),
        ("BS 31-03-2024 v1.xlsx", set()),
        ("Payroll Nov 2021.xlsx", set()),
        ("Bank 03-04-2024.csv", set()),
    ],
)
def test_the_years_a_file_name_states(name: str, years: set[int]) -> None:
    assert years_named(name) == years


def test_a_name_is_compared_with_the_companys_years() -> None:
    half = (date(2025, 4, 1), date(2025, 9, 30))
    assert another_year("TB FY26.xlsx", half, "FY26-H1", 4) is None
    calendar = (date(2023, 1, 1), date(2023, 12, 31))
    assert another_year("TB FY23.xlsx", calendar, "FY23", 1) is None
    assert another_year("TB FY23.xlsx", calendar, "FY23", 4) is None
    assert "its name says FY22" in (another_year("TB FY22.xlsx", calendar, "FY23", 1) or "")


def test_a_load_says_the_name_is_of_another_year_and_names_the_file_it_replaces(
    tmp_path: Path,
) -> None:
    root = engagement_root(tmp_path)
    right = rf.write_trial_balance(tmp_path / "TB 24-25.xlsx", rf.TB_FY25, rf.PERIOD_FY25)
    wrong = Path(shutil.copy(right, tmp_path / "TB_23-24.xlsx"))
    wrong.write_bytes(right.read_bytes() + b"\0")

    def load(path: Path) -> list[str]:
        return ingest_source(
            run(root), load_config(root), "acme", path, "trial_balance", None
        ).lines

    assert not [x for x in load(right) if "its name says" in x or x.startswith("replaces")]
    said = load(wrong)
    assert (
        "its name says FY24, its content is FY25: loaded as its content; FY24 may be missing, ask "
        "the company for it"
    ) in said
    assert "replaces TB 24-25.xlsx: the same kind and period" in said

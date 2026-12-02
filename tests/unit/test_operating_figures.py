"""Operating figures (SPEC-23 row 7): a measure in a formula keeps its unit of measure, a reading
is checked line by line against the confirmed measures, and packs are reference material read from
two folders under one name each."""

from decimal import Decimal
from pathlib import Path

import pytest

from fin import packs
from fin.audit.errors import (
    FigureReadingInvalid,
    MeasureInvalid,
    MeasureUnknown,
    PackInvalid,
    SavedMetricInvalid,
)
from fin.audit.logger import Run
from fin.figures import measures
from fin.figures.reading import COLUMNS, read_figures
from fin.metrics.formula import Catalogue, compile_formula, view_sql
from fin.periods import Calendar

CATALOGUE = Catalogue(
    metrics={},
    accounts={"cost_of_materials": "rupees", "revenue": "rupees"},
    measures={"production": "MT", "sales_volume": "KG"},
    unconfirmed=frozenset({"despatches"}),
)
GOOD = 'standalone,2025-03-31,12,Unit 1 Foundry,production,MT,"6,100",Production!E5'


def test_rupees_over_a_measure_is_a_per_unit_figure_from_the_operating_figures() -> None:
    compiled = compile_formula("cost_of_materials / production", "per_unit", CATALOGUE)
    assert ("production", "measure", "same") in compiled.operands
    assert "operating_figures_current" in view_sql({"material_cost_per_unit": compiled})
    assert compile_formula("production", "quantity", CATALOGUE).unit == "quantity"


@pytest.mark.parametrize("formula", ["production + revenue", "production + sales_volume"])
def test_a_quantity_never_adds_to_rupees_or_another_unit(formula: str) -> None:
    with pytest.raises(SavedMetricInvalid):
        compile_formula(formula, "quantity", CATALOGUE)


def test_a_measure_not_confirmed_is_refused_in_a_formula() -> None:
    with pytest.raises(MeasureUnknown):
        compile_formula("despatches / production", "ratio", CATALOGUE)


def _reading(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "reading.csv"
    path.write_text("\n".join([",".join(COLUMNS), *lines]) + "\n", encoding="utf-8")
    return path


def test_a_reading_line_keeps_its_value_as_printed_and_its_cell(tmp_path: Path) -> None:
    (figure,) = read_figures(_reading(tmp_path, GOOD), Calendar(4, []), {"production": "MT"})
    assert (figure.period, figure.value, figure.raw) == ("FY25", Decimal("6100"), "6,100")
    assert (figure.sheet, figure.cell, figure.page) == ("Production", "E5", None)


@pytest.mark.parametrize(
    ("lines", "error"),
    [
        ((GOOD.replace(",MT,", ",KG,"),), FigureReadingInvalid),
        ((GOOD, GOOD), FigureReadingInvalid),
        ((GOOD.replace("production", "despatches"),), MeasureUnknown),
        ((GOOD.replace("standalone", "group"),), FigureReadingInvalid),
        ((GOOD.replace("2025-03-31", "20250331"),), FigureReadingInvalid),
    ],
    ids=["wrong unit", "twice", "not confirmed", "scope", "compact date"],
)
def test_a_reading_line_that_cannot_be_used_stops_the_load(
    tmp_path: Path, lines: tuple[str, ...], error: type[Exception]
) -> None:
    reading = _reading(tmp_path, *lines)
    with pytest.raises(error):
        read_figures(reading, Calendar(4, []), {"production": "MT"})


def test_a_reading_without_its_columns_or_a_measure_without_a_name_is_refused(
    tmp_path: Path,
) -> None:
    (tmp_path / "reading.csv").write_text("item,value\nx,1\n", encoding="utf-8")
    with pytest.raises(FigureReadingInvalid, match="missing columns"):
        read_figures(tmp_path / "reading.csv", Calendar(4, []), {})
    with pytest.raises(MeasureInvalid, match="not a measure name"):
        measures.propose(Run("measure propose", {}, tmp_path), "Bad Name", unit_of_measure="MT",
                         label="L", description="D", actor="ai:claude")  # fmt: skip


def test_the_manufacturing_pack_is_shipped_with_its_starter_proposals(tmp_path: Path) -> None:
    assert [p["name"] for p in packs.list_packs(tmp_path)] == ["manufacturing"]
    found = packs.show(tmp_path, "manufacturing")
    assert [m["measure"] for m in found["proposals"]["measures"]] == [
        "production",
        "installed_capacity",
    ]
    assert "## Pitfalls" in found["guide"]
    with pytest.raises(PackInvalid):
        packs.show(tmp_path, "retail")


def test_a_data_folder_pack_may_not_take_a_shipped_name(tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "manufacturing.md").write_text("# mine\n", encoding="utf-8")
    with pytest.raises(PackInvalid):
        packs.list_packs(tmp_path)
    (tmp_path / "packs" / "manufacturing.md").unlink()
    (tmp_path / "packs" / "dairy.json").write_text("[]", encoding="utf-8")
    with pytest.raises(PackInvalid):
        packs.show(tmp_path, "dairy")

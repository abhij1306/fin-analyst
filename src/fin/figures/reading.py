"""The operating figures reading (`fin figures load <co> <reading.csv> --from <document>`): a UTF-8
CSV with a header row and one row per figure, written by Claude from the document's pages or
cells. Columns, in any order:

- `scope`: standalone or consolidated.
- `period_end`: YYYY-MM-DD; `period_months`: the length in months (the period of the company's
  calendar that both name, `fin.periods`: a year, as defined, or a quarter, half or nine months).
- `item`: what the figure is of, as printed (a product, plant or stock group).
- `measure`: a confirmed measure (`fin measure list`); `unit_of_measure`: as printed, and the
  measure's own unit.
- `value_as_printed`: the figure exactly as printed (`1,234.5`, `-` for nil); never computed.
- `source`: a page number from 1 (`12`, `p12`, `page 12`) or `Sheet!B7`.

E725 names the CSV line of anything that cannot be used; E726 for a measure that is not
confirmed.
"""

import csv
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from fin.audit.errors import FigureReadingInvalid, FinError, MeasureUnknown
from fin.config import SCOPES
from fin.extract.reading import _source
from fin.extract.units import parse_figure
from fin.periods import Calendar

COLUMNS = ("scope", "period_end", "period_months", "item", "measure", "unit_of_measure",
           "value_as_printed", "source")  # fmt: skip


@dataclass(frozen=True)
class Figure:
    line: int
    scope: str
    fiscal_year: str
    period: str
    period_end: date
    period_months: int
    item: str
    measure: str
    unit_of_measure: str
    value: Decimal
    raw: str
    page: int | None
    sheet: str | None
    cell: str | None


def read_figures(path: Path, cal: Calendar, measures: dict[str, str]) -> list[Figure]:
    """Parse and check a reading against the confirmed `measures` ({measure: unit of measure}).
    E725 for a file or line that cannot be used, E726 for a measure that is not confirmed."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise FigureReadingInvalid(f"{path.name}: cannot read the reading ({exc})") from exc
    if not rows:
        raise FigureReadingInvalid(f"{path.name}: the reading has no lines")
    missing = [c for c in COLUMNS if c not in rows[0]]
    if missing:
        raise FigureReadingInvalid(f"{path.name}: missing columns {', '.join(missing)}")
    figures = [_line(path.name, n, row, cal, measures) for n, row in enumerate(rows, 2)]
    seen: dict[tuple[str, str, str, str], int] = {}
    for f in figures:
        key = (f.period, f.scope, f.item, f.measure)
        if key in seen:
            raise FigureReadingInvalid(
                f"{path.name} line {f.line}: {f.measure} of {f.item!r} for {f.period} "
                f"{f.scope} is already on line {seen[key]}"
            )
        seen[key] = f.line
    return figures


def _line(
    name: str, n: int, row: dict[str, str | None], cal: Calendar, measures: dict[str, str]
) -> Figure:
    where = f"{name} line {n}"
    cells = {c: " ".join((row.get(c) or "").split()) for c in COLUMNS}
    if cells["scope"] not in SCOPES:
        raise FigureReadingInvalid(f"{where}: scope {cells['scope']!r} is not one of {SCOPES}")
    if not cells["item"]:
        raise FigureReadingInvalid(f"{where}: no item (the product, plant or group it is of)")
    measure, unit = cells["measure"], cells["unit_of_measure"]
    if measure not in measures:
        raise MeasureUnknown(
            f"{where}: {measure!r} is not a confirmed measure (`uv run fin measure list`); "
            "Claude proposes it (`fin measure propose`) and the user confirms it. Nothing loaded"
        )
    if unit != measures[measure]:
        raise FigureReadingInvalid(
            f"{where}: unit of measure {unit!r}; {measure} is in {measures[measure]!r}"
        )
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cells["period_end"]):
            raise ValueError(cells["period_end"])
        period_end = date.fromisoformat(cells["period_end"])
    except ValueError as exc:
        raise FigureReadingInvalid(
            f"{where}: period_end {cells['period_end']!r} is not YYYY-MM-DD"
        ) from exc
    months = int(cells["period_months"]) if cells["period_months"].isdigit() else 0
    found = cal.part(period_end, months)
    if found is None:
        raise FigureReadingInvalid(
            f"{where}: no period of {cells['period_months']!r} months ends on "
            f"{period_end.isoformat()} (`fin period list`)"
        )
    value = parse_figure(cells["value_as_printed"])
    if value is None:
        raise FigureReadingInvalid(
            f"{where}: {cells['value_as_printed']!r} is not a figure as printed"
        )
    try:
        page, sheet, cell = _source(cells["source"], where)
    except FinError as exc:
        raise FigureReadingInvalid(str(exc).split(": ", 1)[-1]) from exc
    return Figure(n, cells["scope"], found.fiscal_year, found.period, period_end,
                  months, cells["item"], measure, unit, value, cells["value_as_printed"], page,
                  sheet, cell)  # fmt: skip

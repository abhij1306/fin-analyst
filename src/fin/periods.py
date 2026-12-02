"""The company's financial years as they are defined, and their parts: one `fiscal_periods` table
per company database, which every date a period stands for is read from (docs/product.md,
"Periods").

A year is defined by its first and last day. The years a document states (each flow column of a
year's length; a trial balance export for 1 January 2023 to 31 March 2024) are stored in
`defined_years` with the document that defined them, in its load's transaction
(`fin.period_conflicts`); the other years follow from them in steps of twelve months, backwards
from the first and forwards from the last, and with none defined from the fiscal year start in
config.toml (`fiscal_year_start_month`). The months between two defined years that a step of
twelve does not fill make one year of their own, so a change of year end leaves a short (or long)
year between.

A year's name is `FY` and the calendar year of its last day (31 March 2025 is FY25, 31 December
2023 is FY23). When two years end in one calendar year (a change from March to December), the
twelve-month one keeps the name and the other is `FY24T`: no label moves. A twelve-month year has
quarters (`FY26-Q1`), halves (`FY26-H1`) and nine months (`FY26-9M`), counted from its own first
day; a year of another length has none.

`fiscal_periods` is written when a load defines a year, and when a database is opened whose
periods differ from its calendar (made, or config.toml's start month changed: `stale`; E202 when
that would move a period loaded rows are in). `fin period list` shows the years.

`prior` is the period of the same kind a year before when its months are the same (growth, CAGR,
TTM and `[year-1]` compare only those); `previous` is that period whatever its length (an opening
balance), `quarter_before` the quarter before. Labels keep their order: a year's `ordinal` counts
the years.
"""

import calendar as months_calendar
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import FinError, PeriodsNotDetected
from fin.db.conn import connect
from fin.paths import company_db_path

FIRST, LAST = date(2000, 1, 1), date(2099, 12, 31)
DEFAULT_START_MONTH = 4
YEAR, HALF, QUARTER, NINE = "year", "half", "quarter", "nine_months"
COLUMNS = (
    "period", "fiscal_year", "period_start", "period_end", "months", "kind", "prior", "previous",
    "quarter_before", "ordinal",
)  # fmt: skip
PARTS = (
    (QUARTER, 3, ((1, 3), (2, 6), (3, 9), (4, 12)), "Q"),
    (HALF, 6, ((1, 6), (2, 12)), "H"),
    (NINE, 9, ((None, 9),), "9M"),
)


@dataclass(frozen=True)
class Period:
    label: str
    fiscal_year: str
    start: date
    end: date
    months: int
    kind: str
    prior: str | None
    previous: str | None
    quarter_before: str | None
    ordinal: int

    def row(self) -> list[Any]:
        return [self.label, self.fiscal_year, self.start, self.end, self.months, self.kind,
                self.prior, self.previous, self.quarter_before, self.ordinal]  # fmt: skip


def is_year(period: str) -> bool:
    """Whether a period name is a year (`FY25`), not a part of one (`FY26-Q1`) or a stub."""
    return "-" not in period


def month_end(day: date) -> date:
    return day.replace(day=months_calendar.monthrange(day.year, day.month)[1])


def shift(day: date, months: int) -> date:
    """The first of the month `months` after the month of `day` (negative: before)."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def months_between(start: date, end: date) -> int:
    """Whole months from `start` (a first of the month) to `end` (a month end), rounded."""
    after = end + timedelta(days=1)
    return (
        (after.year - start.year) * 12
        + after.month
        - start.month
        + round((after.day - start.day) / 30)
    )


def _spans(start_month: int, defined: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Every year from FIRST to LAST: the defined ones, and twelve-month steps around them."""
    anchors = defined or [(date(2024 if start_month > 1 else 2025, start_month, 1),
                           shift(date(2024 if start_month > 1 else 2025, start_month, 1), 12)
                           - timedelta(days=1))]  # fmt: skip
    years: list[tuple[date, date]] = []
    start = anchors[0][0]
    while start > FIRST:
        start = shift(start, -12)
        years.insert(0, (start, shift(start, 12) - timedelta(days=1)))
    for n, (first, last) in enumerate(anchors):
        years.append((first, last))
        stop = anchors[n + 1][0] if n + 1 < len(anchors) else None
        start = last + timedelta(days=1)
        while start <= (stop - timedelta(days=1) if stop else LAST):
            end = shift(start, 12) - timedelta(days=1)
            end = min(end, stop - timedelta(days=1)) if stop else end
            years.append((start, end))
            start = end + timedelta(days=1)
    return years


def _labels(years: list[tuple[date, date]]) -> list[str]:
    """Each year's name: `FY` and the calendar year of its last day. Two years ending in one
    calendar year (a change from March to December) never rename another year: the twelve-month
    one (else the first) keeps the name, the other is marked as the transition year, `FY24T`."""
    names = [f"FY{end.year % 100:02d}" for _, end in years]
    for n in range(len(years)):
        twins = [m for m, name in enumerate(names) if name == names[n] and m != n]
        keeper = min([n, *twins], key=lambda m: (months_between(*years[m]) != 12, years[m][0]))
        if twins and keeper != n:
            names[n] += "T" * (1 + sum(1 for m in twins if m < n and m != keeper))
    return names


def _part(
    year: Period, before: dict[str, Period], part: tuple[str, int, int | None, int, str]
) -> Period:
    """One quarter, half or nine months of a twelve-month year, with its comparable prior."""
    kind, months, n, upto, mark = part
    label = f"{year.label}-{mark}{n}" if n is not None else f"{year.label}-{mark}"
    ago = label.replace(year.label, year.previous, 1) if year.previous else None
    prior = ago if ago in before else None
    end = shift(year.start, upto) - timedelta(days=1)
    start = shift(year.start, upto - months)
    return Period(label, year.label, start, end, months, kind, prior, prior, None, year.ordinal)


def _parts(year: Period, before: dict[str, Period]) -> list[Period]:
    if year.months != 12:
        return []
    out = [
        _part(year, before, (kind, months, n, upto, mark))
        for kind, months, positions, mark in PARTS
        for n, upto in positions
    ]
    last = before.get(f"{year.previous}-Q4") if year.previous else None
    was = last.label if last else None
    for n, part in enumerate(out):
        if part.kind == QUARTER:
            out[n] = replace(part, quarter_before=was)
            was = part.label
    return out


def build(start_month: int, defined: Iterable[tuple[date, date]] = ()) -> list[Period]:
    """Every period from the configured start and the defined years (sorted, not overlapping)."""
    years = _spans(start_month, sorted(defined))
    out: list[Period] = []
    made: dict[str, Period] = {}
    labelled = [
        (span, label)
        for span, label in zip(years, _labels(years), strict=True)
        if FIRST.year <= span[1].year <= LAST.year
    ]
    for n, ((start, end), name) in enumerate(labelled):
        last_year = next((p for p in reversed(out) if p.kind == YEAR), None)
        months = months_between(start, end)
        prior = last_year.label if last_year and last_year.months == months else None
        year = Period(name, name, start, end, months, YEAR, prior,
                      last_year.label if last_year else None, None, n)  # fmt: skip
        out.append(year)
        made[name] = year
        for part in _parts(year, made):
            out.append(part)
            made[part.label] = part
    return out


@dataclass
class Calendar:
    """The periods of one company (`build`), with what a load defines while it reads."""

    start_month: int
    defined: list[tuple[date, date]]
    added: list[tuple[date, date]] = field(default_factory=list)
    stated: list[tuple[date, date]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._index()

    def _index(self) -> None:
        self.periods = build(self.start_month, [*self.defined, *self.added])
        self.by_label = {p.label: p for p in self.periods}
        self.years = [p for p in self.periods if p.kind == YEAR]

    def year_of(self, day: date) -> Period | None:
        """The year holding `day`."""
        return next((y for y in self.years if y.start <= day <= y.end), None)

    def label_on(self, day: date) -> str | None:
        found = self.year_of(day)
        return found.label if found else None

    def fiscal_year(self, day: date) -> str:
        """The name of the year holding `day`. E202 outside the years 2000 to 2099."""
        found = self.year_of(day)
        if found is None:
            raise PeriodsNotDetected(f"{day.isoformat()} is outside the years 2000 to 2099")
        return found.label

    def find(self, start: date, end: date) -> Period | None:
        """The period from `start` to `end`, if there is one."""
        return next((p for p in self.periods if p.start == start and p.end == end), None)

    def part(self, end: date, months: int) -> Period | None:
        """The period of `months` ending on `end`: a year, or a part of a twelve-month year."""
        return next((p for p in self.periods if p.end == end and p.months == months), None)

    def overlapping(self, start: date, end: date) -> tuple[date, date] | None:
        """A defined year that `start` to `end` overlaps without being it."""
        return next(
            (
                (a, b)
                for a, b in [*self.defined, *self.added]
                if a <= end and start <= b and (a, b) != (start, end)
            ),
            None,
        )

    def copy(self) -> "Calendar":
        return Calendar(self.start_month, list(self.defined), list(self.added), list(self.stated))

    def adopt(self, other: "Calendar") -> None:
        """Take the years `other` (a `copy`) defined."""
        self.defined, self.added, self.stated = other.defined, other.added, other.stated
        self._index()

    def define(self, start: date, end: date) -> Period:
        """The year from `start` to `end` as a document states it: `stated` when it is a year of
        the calendar already, else `added`, a defined year it overlaps giving way."""
        span = (start, end)
        found = self.find(start, end)
        if found is not None and found.kind == YEAR:
            if span not in (*self.defined, *self.added, *self.stated):
                self.stated.append(span)
            return found
        self.defined = [d for d in self.defined if not (d[0] <= end and start <= d[1])]
        self.added = [d for d in self.added if not (d[0] <= end and start <= d[1])]
        self.added.append(span)
        self._index()
        year = self.find(start, end)
        assert year is not None  # noqa: S101
        return year


def years_defined(con: duckdb.DuckDBPyConnection) -> list[tuple[date, date]]:
    return [
        (a, b)
        for a, b in con.execute(
            "SELECT period_start, period_end FROM defined_years ORDER BY period_start"
        ).fetchall()
    ]


def calendar_for(root: Path, company: str, start_month: int) -> Calendar:
    """The company's calendar before a load: the configured start and the years its database
    defines (none before it has one)."""
    db = company_db_path(root, company)
    if not db.is_file():
        return Calendar(start_month, [])
    with connect(db) as con:
        return read(con, start_month)


def read(con: duckdb.DuckDBPyConnection, start_month: int) -> Calendar:
    """The company's calendar: the configured start and the years its database defines."""
    return Calendar(start_month, years_defined(con))


def insert_years(
    con: duckdb.DuckDBPyConnection,
    spans: Iterable[tuple[date, date]],
    source: str,
    run_id: str,
    doc_id: int | None = None,
) -> None:
    """Store years as defined by `source` (a document, `doc_id`, or a source export)."""
    for start, end in spans:
        con.execute(
            "INSERT INTO defined_years (period_start, period_end, source, run_id, doc_id) "
            "VALUES (?, ?, ?, ?, ?)",
            [start, end, source, run_id, doc_id],
        )


def stale(con: duckdb.DuckDBPyConnection, path: Path) -> Calendar | None:
    """The calendar to write when the company database at `path` (`con`) holds other periods: the
    start month of its data folder's config.toml (fin's default, April, for a database outside a
    data folder) and the years it defines. None when they agree, it has no `fiscal_periods` yet
    (being made) or config.toml cannot be read (the periods stay as last written)."""
    from fin.config import load_config
    from fin.playbook.values import location

    root, _ = location(path)
    made = con.execute(
        "SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'main' "
        "AND table_name = 'fiscal_periods'"
    ).fetchall()
    if made != [(1,)]:
        return None
    try:
        month = DEFAULT_START_MONTH if root is None else load_config(root).fiscal_year_start_month
        cal = read(con, month)
        held = con.execute(
            "SELECT period, period_start FROM fiscal_periods WHERE kind = 'year' ORDER BY ordinal"
        ).fetchall()
    except FinError:
        return None
    return None if held == [(y.label, y.start) for y in cal.years] else cal


_MOVED = """
WITH files AS (
    SELECT s.*, EXISTS (SELECT 1 FROM findings f WHERE f.file_id = s.file_id
        AND f.check_name = 'period_conflict' AND f.status = 'open') AS conflict
    FROM source_files s
)
SELECT DISTINCT c.period, d.file_name FROM current_facts c JOIN documents d USING (doc_id)
LEFT JOIN fiscal_periods p ON p.period = c.period WHERE p.period_end IS DISTINCT FROM c.period_end
UNION SELECT DISTINCT r.period, s.file_name FROM register_lines r
JOIN files s USING (file_id) LEFT JOIN fiscal_periods p ON p.period = r.period
WHERE s.status IN ('loaded', 'held') AND NOT s.conflict AND r.period IS NOT NULL
    AND NOT contains(r.period, 'YTD')
    AND r.invoice_date NOT BETWEEN coalesce(p.period_start, DATE '9999-12-31') AND p.period_end
UNION SELECT DISTINCT s.period, s.file_name FROM files s
LEFT JOIN fiscal_periods p USING (period)
WHERE s.status IN ('loaded', 'held') AND NOT s.conflict AND NOT contains(s.period, '-')
    AND (p.period IS NULL OR s.period_start < p.period_start OR s.period_end > p.period_end)
ORDER BY 1, 2
"""


def rewrite(con: duckdb.DuckDBPyConnection, cal: Calendar) -> bool:
    """Re-write `fiscal_periods` from `cal` when it differs (True), in the caller's transaction."""
    rows = [p.row() for p in cal.periods]
    names = ", ".join(COLUMNS)
    found = con.execute(f"SELECT {names} FROM fiscal_periods").fetchall()  # noqa: S608
    if {tuple(r) for r in found} == {tuple(r) for r in rows}:
        return False
    con.execute("DELETE FROM fiscal_periods")
    marks = ", ".join("?" for _ in COLUMNS)
    con.executemany(f"INSERT INTO fiscal_periods ({names}) VALUES ({marks})", rows)  # noqa: S608
    return True


def moved(con: duckdb.DuckDBPyConnection) -> list[tuple[str, str]]:
    """(period, file) of each stored row whose period no longer holds its date: figures, and the
    register lines and source files of loaded and held files (one held for a `period_conflict`
    is read with its own years, so it is left out) named by one year (a stub or a span such as
    FY24-FY25 is the engagement's). A bank line's period is read from its date when it is used."""
    return [(period, name) for period, name in con.execute(_MOVED).fetchall()]


def listed(rows: list[tuple[str, str]]) -> str:
    by_file: dict[str, list[str]] = {}
    for period, name in rows:
        by_file.setdefault(name, []).append(period)
    return "; ".join(f"{name} ({', '.join(ps)})" for name, ps in by_file.items())


def sync(con: duckdb.DuckDBPyConnection, cal: Calendar, source: str = "the calendar") -> None:
    """Re-write `fiscal_periods` from `cal` when it differs, in the caller's transaction. E202
    (roll it back) when that moves a period stored rows are in: a change of config.toml's start
    month after rows are loaded (a document's year that would is a finding instead,
    `fin.period_conflicts`)."""
    if rewrite(con, cal) and (found := moved(con)):
        raise PeriodsNotDetected(
            f"{source}: it would move periods that loaded rows are in: {listed(found)} "
            "(`fin period list`). Nothing changed"
        )


def stored(con: duckdb.DuckDBPyConnection) -> dict[str, Period]:
    """The periods `fiscal_periods` holds, by name: what a reader of the database uses."""
    names = ", ".join(COLUMNS)
    rows = con.execute(f"SELECT {names} FROM fiscal_periods").fetchall()  # noqa: S608
    return {r[0]: Period(*r) for r in rows}


def years(root: Path, company: str) -> list[dict[str, Any]]:
    """The company's years for `fin period list`: from the first one defined or the year of the
    earliest figure (else last year) to the year after the latest figure (else next year), with
    the document that defined each. E001 with no company database."""
    with connect(company_db_path(root, company)) as con:
        rows = con.execute(
            "WITH b AS (SELECT coalesce(least((SELECT min(period_start) FROM defined_years), "
            "min(period_end)), current_date - 366) AS low, "
            "coalesce(max(period_end), current_date) + 366 AS high FROM facts) "
            "SELECT p.period, p.period_start, p.period_end, p.months, p.prior, d.source "
            "FROM fiscal_periods p LEFT JOIN defined_years d USING (period_start, period_end), b "
            "WHERE p.kind = 'year' AND p.period_end >= b.low AND p.period_start <= b.high "
            "ORDER BY p.ordinal"
        ).fetchall()
    keys = ("period", "start", "end", "months", "prior", "defined_by")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def format_years(company: str, rows: list[dict[str, Any]]) -> list[str]:
    out = [f"{company}: {len(rows)} years"]
    for r in rows:
        prior = r["prior"] or "none comparable"
        by = f"defined by {r['defined_by']}" if r["defined_by"] else "twelve months"
        dates = f"{r['start']} to {r['end']}"
        out.append(f"  {r['period']}  {dates}  {r['months']} months  prior {prior}  {by}")
    return out

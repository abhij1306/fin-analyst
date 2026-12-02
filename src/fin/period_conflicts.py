"""Years a company document or a source export states that disagree with the years loaded
(docs/product.md, "Financial years").

A document states its years (`documents.defines`: each flow column of a year's length,
`fin.extract.periods`). Its check (`fin.findings.check_document`) applies them: a year the database
does not define yet is stored in `defined_years` with the document, and `fiscal_periods` re-written.
When a year it states overlaps one defined differently, or a year it adds would move a period that
loaded rows are in, nothing is applied: the document is held with a `period_conflict` finding (E411)
naming both files and both definitions, and its figures stay out of current figures. Load order
does not matter: whichever file comes second is the one held. A source export of twelve months or
more that is no year of the calendar is checked the same way when it loads (`for_source`): a
conflict holds the file (`source_files.status = 'held'`, `fin.diligence.loading`).

The finding goes when the conflict does: the other document deleted (`restate` keeps the years
other documents still state) and the held one checked again. Accepting it (`fin findings accept`)
makes the held file's definition win (`win`): the years it overlaps are dropped, its own are
defined, `fiscal_periods` re-written and every figure named again from its date and length. When a
figure, a register line or a source file would then be in no period, nothing is accepted (E202):
delete one of the two files instead.
"""

import json
from collections.abc import Iterable
from datetime import date
from typing import Any

import duckdb

from fin import periods
from fin.audit.errors import PeriodsNotDetected
from fin.audit.logger import Run
from fin.config import load_config

CHECK = "period_conflict"
CODE = "E411"
Span = tuple[date, date]


def encode(spans: Iterable[Span]) -> str | None:
    """`documents.defines`: the years a document states, as JSON."""
    found = sorted(set(spans))
    return json.dumps([[a.isoformat(), b.isoformat()] for a, b in found]) if found else None


def stated(con: duckdb.DuckDBPyConnection, doc_id: int) -> tuple[str, list[Span]]:
    """(file name, the years it states) of a document."""
    row = con.execute(
        "SELECT file_name, defines FROM documents WHERE doc_id = ?", [doc_id]
    ).fetchone()
    assert row is not None  # noqa: S101
    spans = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in json.loads(row[1] or "[]")]
    return row[0], spans


def _calendar(run: Run, con: duckdb.DuckDBPyConnection) -> periods.Calendar:
    return periods.read(con, load_config(run.root).fiscal_year_start_month)


def _days(span: Span) -> str:
    return f"{span[0].isoformat()} to {span[1].isoformat()}"


def _defined_by(con: duckdb.DuckDBPyConnection, span: Span) -> str:
    row = con.execute(
        "SELECT source FROM defined_years WHERE period_start = ? AND period_end = ?", list(span)
    ).fetchone()
    return row[0] if row else "a source export"


def _row(doc_id: int | None, name: str, what: tuple[str, str, str], message: str) -> dict[str, Any]:
    period, other, other_source = what
    return {
        "doc_id": doc_id,
        "file_name": name,
        "check_name": CHECK,
        "code": CODE,
        "finding": "conflict",
        "period": period,
        "label": "fiscal year",
        "other_file": other,
        "other_source": other_source,
        "message": message,
    }


_NEXT = (
    "; accept the finding to make this file's year the one (the other years follow it), or "
    "delete one of the two files"
)


def _overlaps(
    con: duckdb.DuckDBPyConnection,
    cal: periods.Calendar,
    source: tuple[str, int | None],
    spans: list[Span],
) -> list[dict[str, Any]]:
    """A finding row for each year of `spans` that overlaps one `cal` defines differently."""
    name, doc_id = source
    rows = []
    for span in spans:
        clash = cal.overlapping(*span)
        if clash is not None:
            other = _defined_by(con, clash)
            rows.append(
                _row(
                    doc_id,
                    name,
                    (_days(span), other, f"defines {_days(clash)}"),
                    f"it states a year from {_days(span)}; {other} defines one from "
                    f"{_days(clash)} (`fin period list`){_NEXT}",
                )
            )
    return rows


def check(run: Run, con: duckdb.DuckDBPyConnection, doc_id: int) -> list[dict[str, Any]]:
    """Apply the years the document states, in the caller's transaction, or return the
    `period_conflict` finding rows that keep them out (nothing applied)."""
    name, spans = stated(con, doc_id)
    cal = _calendar(run, con)
    new = [s for s in spans if s not in cal.defined]
    rows = _overlaps(con, cal, (name, doc_id), new)
    if rows or not new:
        return rows
    for span in new:
        cal.define(*span)
    periods.insert_years(con, new, name, run.run_id, doc_id)
    found = [m for m in periods.moved(con) if m[1] != name] if periods.rewrite(con, cal) else []
    if not found:
        return []
    con.execute(
        "DELETE FROM defined_years WHERE doc_id = ? AND list_contains(?::DATE[], period_start)",
        [doc_id, [a for a, _ in new]],
    )
    periods.rewrite(con, _calendar(run, con))
    return _moving(doc_id, name, new, found)


def accepted(con: duckdb.DuckDBPyConnection, doc_id: int) -> bool:
    """True when the document has an accepted `period_conflict` finding still standing."""
    row = con.execute(
        "SELECT count(*) FROM findings WHERE doc_id = ? AND check_name = ? AND status = 'accepted'",
        [doc_id, CHECK],
    ).fetchone()
    return bool(row and row[0])


_NAMED = """
CREATE OR REPLACE TEMP TABLE renamed AS
WITH y AS (SELECT period_start, period_end FROM fiscal_periods WHERE kind = 'year')
SELECT f.raw_id, coalesce(m.period, b.period) AS period,
    coalesce(m.fiscal_year, b.fiscal_year) AS fiscal_year, coalesce(m.months, b.months) AS months
FROM facts f JOIN raw_values r USING (raw_id)
LEFT JOIN fiscal_periods m ON r.statement <> 'balance_sheet'
    AND m.period_end = f.period_end AND m.months = f.period_months
LEFT JOIN y ON r.statement = 'balance_sheet'
    AND f.period_end BETWEEN y.period_start AND y.period_end
LEFT JOIN fiscal_periods b ON b.period_start = y.period_start AND b.period_end = f.period_end
"""
_LOST = """
SELECT DISTINCT d.file_name, f.period FROM renamed n JOIN facts f USING (raw_id)
JOIN documents d USING (doc_id) WHERE n.period IS NULL ORDER BY 1, 2
"""
_RENAMED = """
UPDATE facts SET period = n.period, fiscal_year = n.fiscal_year, period_months = n.months
FROM renamed n WHERE facts.raw_id = n.raw_id AND n.period IS NOT NULL
"""


def override(run: Run, con: duckdb.DuckDBPyConnection, doc_id: int) -> None:
    """The document's years win (`win`)."""
    name, spans = stated(con, doc_id)
    win(run, con, (name, doc_id), spans)


def win(
    run: Run,
    con: duckdb.DuckDBPyConnection,
    source: tuple[str, int | None],
    spans: list[Span],
) -> None:
    """The years of a held document (`source`: its name and doc_id) or source export (doc_id None)
    win, in the caller's transaction: the defined years they overlap are dropped, theirs stored,
    `fiscal_periods` re-written and every figure named again (a flow figure by its last day and
    length, a balance by its date). E202 when a figure would be in no period, or a register line or
    source file would move (roll it back)."""
    name, doc_id = source
    for start, end in spans:
        con.execute(
            "DELETE FROM defined_years WHERE period_start <= ? AND period_end >= ?", [end, start]
        )
    periods.insert_years(con, spans, name, run.run_id, doc_id)
    periods.rewrite(con, _calendar(run, con))
    con.execute(_NAMED)
    lost = con.execute(_LOST).fetchall()
    con.execute(_RENAMED)
    con.execute("DROP TABLE renamed")
    con.execute(
        "UPDATE documents SET fiscal_year = p.period FROM fiscal_periods p WHERE p.kind = 'year' "
        "AND documents.period_end BETWEEN p.period_start AND p.period_end"
    )
    found = sorted({*lost, *((other, period) for period, other in periods.moved(con))})
    if found:
        raise PeriodsNotDetected(
            f"{name}: its years ({', '.join(_days(s) for s in spans)}) would leave rows in no "
            f"period: {periods.listed([(p, f) for f, p in found])}. Nothing accepted; delete one "
            "of the two files instead"
        )


def for_source(
    run: Run, con: duckdb.DuckDBPyConnection, cal: periods.Calendar, name: str
) -> list[dict[str, Any]]:
    """Apply the years a source export added in `cal` (read with them, `fin.extract.periods`), in
    the caller's transaction, or return the `period_conflict` finding rows that keep them out
    (nothing applied; the load holds the file, `fin.diligence.loading.hold`)."""
    if not cal.added:
        return []
    db = _calendar(run, con)
    rows = _overlaps(con, db, (name, None), cal.added)
    if rows:
        return rows
    for span in cal.added:
        db.define(*span)
    periods.insert_years(con, cal.added, name, run.run_id)
    found = [m for m in periods.moved(con) if m[1] != name] if periods.rewrite(con, db) else []
    if not found:
        return []
    con.execute(
        "DELETE FROM defined_years WHERE source = ? AND doc_id IS NULL "
        "AND list_contains(?::DATE[], period_start)",
        [name, [a for a, _ in cal.added]],
    )
    periods.rewrite(con, _calendar(run, con))
    return _moving(None, name, cal.added, found)


def _moving(
    doc_id: int | None, name: str, new: list[Span], found: list[tuple[str, str]]
) -> list[dict[str, Any]]:
    """A finding row for each file whose rows the years `new` would move (`found`)."""
    years = ", ".join(_days(s) for s in new)
    by_file: dict[str, list[str]] = {}
    for period, other in found:
        by_file.setdefault(other, []).append(period)
    return [
        _row(
            doc_id,
            name,
            (years, other, f"holds {', '.join(moving)}"),
            f"the year it states ({years}) would move periods that {other} holds: "
            f"{', '.join(moving)} (`fin period list`){_NEXT}",
        )
        for other, moving in by_file.items()
    ]


def file_accepted(con: duckdb.DuckDBPyConnection, file_id: int) -> bool:
    """True when the source file has an accepted `period_conflict` finding still standing."""
    row = con.execute(
        "SELECT count(*) FROM findings WHERE file_id = ? AND check_name = ? "
        "AND status = 'accepted'",
        [file_id, CHECK],
    ).fetchone()
    return bool(row and row[0])


def removing(con: duckdb.DuckDBPyConnection, ids: list[int]) -> list[tuple[Any, ...]]:
    """The defined years of documents about to be deleted (their rows go with the documents)."""
    return con.execute(
        "SELECT period_start, period_end, source, run_id FROM defined_years "
        "WHERE list_contains(?::INTEGER[], doc_id)",
        [ids],
    ).fetchall()


def restate(run: Run, con: duckdb.DuckDBPyConnection, removed: list[tuple[Any, ...]]) -> None:
    """After documents are deleted: each year they defined that another document states is defined
    by that one; the others go, unless that would move a period loaded rows are in (then they stay,
    with no document). `fiscal_periods` follows, in the caller's transaction."""
    if not removed:
        return
    left = []
    for start, end, source, run_id in removed:
        span = json.dumps([start.isoformat(), end.isoformat()])
        other = con.execute(
            "SELECT doc_id, file_name FROM documents WHERE status IN ('loaded', 'held') "
            "AND contains(coalesce(defines, ''), ?) ORDER BY doc_id LIMIT 1",
            [span],
        ).fetchone()
        if other is not None:
            periods.insert_years(con, [(start, end)], other[1], run_id, other[0])
        else:
            left.append((start, end, source, run_id))
    if periods.rewrite(con, _calendar(run, con)) and periods.moved(con):
        for start, end, source, run_id in left:
            periods.insert_years(con, [(start, end)], source, run_id)
        periods.rewrite(con, _calendar(run, con))

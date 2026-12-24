"""Payroll snapshot (docs/product.md D3): rows, the unit check and G1's payroll line.

`fin ingest <co> <file> --kind payroll` reads the Sparsh snapshot (one row per employee) with a
column profile (`templates/profiles/sparsh_payroll.toml`, `fin.extract.ledger`). This module says
what the rows mean and holds the rest of the payroll contract:

- the snapshot date from the header gives the file's period: the fiscal year of the engagement
  that contains it, or the stub when it falls inside the stub's dates (E808 otherwise);
- employee name and code are stored as tokens (`EMP-0001`, `ECODE-0001`); a row missing either is
  left out, and a date or amount fin cannot read is stored blank: each is a finding (`fin.unread`);
  a blank amount is NULL, never 0; CTC is optional (a salary register has none);
- a salary register with a sheet per month loads its last month as the snapshot, and says so;
- gross salary and CTC are annual. fin cannot know the unit, so the user confirms it
  (`fin payroll confirm-unit`, table `payroll_units`), and fin warns when the amounts look monthly
  (`looks_monthly`: a median below the playbook rule `payroll_monthly_below`, rupees a year, named
  with its source) at load, in `confirm_unit` and in G1;
- a part year's file may hold the total of its months: the user says how many (`--months`, stored as
  `payroll_units.months`), and it is then the stub's when they are the stub's months
  (`covers_stub`);
- gate G1 gains one line per loaded payroll file, "unit confirmed annual by the user" (or the
  stub's months' total; `checklist`, used by `fin.diligence.gates`); an engagement with no payroll
  file has no such line.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, cast

import duckdb

from fin import wording
from fin.audit.errors import PayrollFileNotFound, SourcePeriodInvalid
from fin.audit.logger import Run
from fin.db.conn import transaction, utcnow
from fin.diligence.engagement import company_database, period_on, require_open
from fin.diligence.loading import clean_text as _text
from fin.diligence.mask import Masker
from fin.extract.ledger import Table, number, parse_date
from fin.extract.profiles import Profile, norm
from fin.extract.units import to_rupees
from fin.periods import Calendar, months_between
from fin.playbook import values
from fin.playbook.resolve import Resolved
from fin.unread import Unreadable, cell, left_out, no_rows

NOT_STATED = {"", "-", "na", "n/a", "n.a", "n.a.", "nil"}

Line = tuple[bool, str]
COLUMNS = (
    'file_id, sheet, "row", snapshot_date, employee_name, employee_code, designation, department, '
    "vertical, sub_vertical, joining_date, resign_date, gross_salary, ctc, run_id"
)


def snapshot_period(
    table: Table, engagement: dict[str, Any], cal: Calendar, name: str
) -> tuple[str, str]:
    """(engagement period, basis) of the snapshot date: the annual period of the engagement it
    falls in ('audited'), or the stub ('unaudited'). E808 when it is in neither."""
    day = table.end
    stub = engagement.get("stub")
    period = period_on(day, engagement, cal)
    if period is not None:
        return period, "unaudited" if period == stub else "audited"
    scope = engagement["periods"].replace(",", ", ") + (f"; stub {stub}" if stub else "")
    raise SourcePeriodInvalid(
        f"{name}: its snapshot date {day.isoformat()} is in {cal.label_on(day)}, "
        f"which is not a period of the open engagement ({scope}). Nothing loaded"
    )


def day(value: Any, profile: Profile, where: str) -> date | None:
    if value is None or norm(value) in NOT_STATED:
        return None
    found = parse_date(value, profile, where)
    if found is None:
        raise Unreadable(
            f"{where}: {str(value).strip()!r} is not a date (profile {profile.name} reads "
            f"{profile.formats})"
        )
    return found


def money(value: Any, profile: Profile, where: str) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return to_rupees(number(value, where), profile.unit or 1)


def read(cells: dict[str, Any], field: str, how: Any, profile: Profile, where: str) -> Any:
    """`how(cell, profile, where)` of the row's `field`, or None when unreadable (noted)."""
    value, at = cells.get(field), f"{where} {field.replace('_', ' ')}"
    return cell(lambda: how(value, profile, at), at, value)


def rows(table: Table, file: dict[str, Any], run_id: str, masker: Masker) -> list[list[Any]]:
    """The `payroll_lines` values (`COLUMNS`) of the table's rows. A row with no employee name or
    code is left out, a date or amount that does not parse is blank (each noted)."""
    profile, out = table.profile, []
    for r in table.rows:
        name, code = _text(r.cells.get("employee_name")), _text(r.cells.get("employee_code"))
        if r.is_named(profile.skip) or {norm(name), norm(code)} & profile.skip:
            continue
        where = f"{file['file_name']} {r.sheet}!row {r.row}"
        if name is None or code is None:
            what = "name" if name is None else "code"
            left_out(r.sheet, r.row, f"{where}: no employee {what} to mask or trace", r.cells)
            continue
        cells = r.cells
        out.append(
            [file["file_id"], r.sheet, r.row, table.end]
            + [masker.token("employee_name", name), masker.token("employee_code", code)]
            + [_text(cells.get(f)) for f in ("designation", "department", "vertical")]
            + [_text(cells.get("sub_vertical"))]
            + [read(cells, f, day, profile, where) for f in ("joining_date", "resign_date")]
            + [read(cells, f, money, profile, where) for f in ("gross_salary", "ctc")]
            + [run_id]
        )
    if not out:
        no_rows(file["file_name"], "employee row")
    return out


@dataclass(frozen=True)
class Monthly:
    looks: bool
    gross: Decimal | None
    ctc: Decimal | None
    below: Resolved

    @property
    def limit(self) -> str:
        return f"under Rs {cast(Decimal, self.below.value):,.0f}: {values.note(self.below)}"


def looks_monthly(con: duckdb.DuckDBPyConnection, file_id: int) -> Monthly:
    """Whether a loaded file's amounts look monthly: the median gross salary or median CTC is under
    the playbook rule payroll_monthly_below. Computed in SQL over the positive amounts."""
    row = con.execute(
        "SELECT median(gross_salary) FILTER (WHERE gross_salary > 0), "
        "median(ctc) FILTER (WHERE ctc > 0) FROM payroll_lines WHERE file_id = ?",
        [file_id],
    ).fetchone()
    assert row is not None
    gross, ctc = (None if v is None else Decimal(str(v)) for v in row)
    below = values.read(con, "payroll_monthly_below")
    limit = cast(Decimal, below.value)
    return Monthly(any(v is not None and v < limit for v in (gross, ctc)), gross, ctc, below)


STATED = {
    "annual": re.compile(r"\b(annual|yearly|p\.? ?a\b)", re.IGNORECASE),
    "monthly": re.compile(r"\b(monthly|p\.? ?m\b)", re.IGNORECASE),
}


def stated(columns: Mapping[str, str]) -> tuple[str, str] | None:
    """(header, annual or monthly) when a salary column's own header says its unit."""
    for header, field in columns.items():
        for unit, words in STATED.items():
            if field in ("gross_salary", "ctc") and words.search(header):
                return header, unit
    return None


def _medians(m: Monthly) -> str:
    shown = [f"{label} Rs {v:,.0f}" for label, v in (("gross", m.gross), ("CTC", m.ctc)) if v]
    medians = "median " + " and ".join(shown) if shown else "no positive amounts"
    return f"{medians}; {m.limit}"


def summary(
    con: duckdb.DuckDBPyConnection,
    company: str,
    file: dict[str, Any],
    masker: Masker,
    columns: Mapping[str, str],
) -> list[str]:
    """What to show after a payroll load: employees, masking, the unit warning and the question
    (`columns`: each header read and its field)."""
    (count,) = con.execute(
        "SELECT count(*) FROM payroll_lines WHERE file_id = ?", [file["file_id"]]
    ).fetchone() or (0,)
    lines = [
        f"payroll {file['period']}: {count} employees as on {file['period_end'].isoformat()}, "
        f"{masker.added} names newly masked (amounts are read as annual rupees)"
    ]
    m = looks_monthly(con, file["file_id"])
    if m.looks:
        lines.append(f"WARNING: the amounts look monthly ({_medians(m)})")
    lines.append(wording.payroll_unit_question(company, file["file_id"], stated(columns)))
    return lines


def covers_stub(engagement: dict[str, Any], period: str, months: int | None) -> bool:
    """Whether a file of `period` whose amounts add up `months` months is of the whole stub."""
    return months is not None and period == engagement.get("stub") and months == months_between(
        engagement["stub_start"], engagement["stub_end"]
    )  # fmt: skip


def confirm_unit(
    run: Run, company: str, refs: list[str], unit: str, months: int | None = None
) -> list[str]:
    """Record the user's statement of payroll files' unit (each ref: a file name or file_id) in one
    transaction. E803 without an open engagement; E820 for no loaded payroll file named: nothing is
    recorded for any."""
    with company_database(run, company, write=True) as con, transaction(con):
        engagement = require_open(con, company)
        files = dict.fromkeys(_named(con, engagement["engagement_id"], ref) for ref in refs)
        looks = {}
        for file_id, _, _ in files:
            con.execute("DELETE FROM payroll_units WHERE file_id = ?", [file_id])
            con.execute(
                "INSERT INTO payroll_units (file_id, unit, run_id, confirmed_at, months) "
                "VALUES (?, ?, ?, ?, ?)",
                [file_id, unit, run.run_id, utcnow(), months],
            )
            looks[file_id] = looks_monthly(con, file_id)
    said = f"the unit is {unit}"
    if months is not None:
        said = f"each amount is the total of {months} months"
    out: list[str] = []
    for file_id, name, period in files:
        m = looks[file_id]
        lines = [f"payroll file_id {file_id} ({name}, {period}): the user confirmed {said}"]
        if unit == "annual" and m.looks:
            lines.append(
                f"note: the amounts look monthly ({_medians(m)}); recorded as the user said"
            )
        if unit == "monthly" and not covers_stub(engagement, period, months):
            lines.append(
                "gate G1 fails until an annual snapshot is loaded: fin does not convert the amounts"
            )
        run.event(
            "payroll",
            "; ".join(lines),
            file=f"{company}/{name}",
            context={"file_id": file_id, "unit": unit, "months": months, "looks_monthly": m.looks},
        )
        out += lines
    return out


def _named(con: duckdb.DuckDBPyConnection, engagement_id: int, ref: str) -> tuple[int, str, str]:
    """(file_id, name, period) of the one loaded payroll file `ref` names. E820."""
    found = con.execute(
        "SELECT file_id, file_name, period, status FROM source_files WHERE kind = 'payroll' "
        "AND engagement_id = ? AND (file_name = ? OR CAST(file_id AS VARCHAR) = ?) "
        "ORDER BY file_id",
        [engagement_id, ref, ref],
    ).fetchall()
    loaded = [f for f in found if f[3] == "loaded"]
    if len(loaded) == 1:
        file_id, name, period, _ = loaded[0]
        return file_id, name, period
    if loaded:
        why = f"{len(loaded)} loaded payroll files match, use the file_id"
    elif found:
        why = "a later snapshot superseded it"
    else:
        why = "no payroll file of that name or id"
    known = ", ".join(
        f"file_id {i} {n}"
        for i, n in con.execute(
            "SELECT file_id, file_name FROM source_files WHERE kind = 'payroll' AND "
            "status = 'loaded' AND engagement_id = ? ORDER BY file_id",
            [engagement_id],
        ).fetchall()
    )
    raise PayrollFileNotFound(
        f"{ref!r}: {why}. Loaded payroll files: {known or 'none'}. Nothing recorded"
    )


def _files(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[Any]:
    return con.execute(
        "SELECT s.file_id, s.file_name, s.period, u.unit, u.months FROM source_files s "
        "LEFT JOIN payroll_units u USING (file_id) WHERE s.kind = 'payroll' AND "
        "s.status = 'loaded' AND s.engagement_id = ? ORDER BY s.file_id",
        [engagement_id],
    ).fetchall()


def checklist(ctx: Any) -> list[Line]:
    """G1's payroll lines (`ctx`: a `fin.diligence.gates.Context`): one per loaded payroll file;
    none when no payroll file is loaded."""
    lines: list[Line] = []
    for file_id, name, period, unit, months in _files(ctx.con, ctx.engagement["engagement_id"]):
        m = looks_monthly(ctx.con, file_id)
        look = f" (the amounts look monthly: {_medians(m)})" if m.looks else ""
        label = f"payroll {name} ({period})"
        if unit == "annual":
            lines.append((True, f"{label}: unit confirmed annual by the user{look}"))
        elif covers_stub(ctx.engagement, period, months):
            lines.append((True, f"{label}: total of {months} months confirmed by the user"))
        elif unit == "monthly":
            what = "monthly" if months is None else f"the total of {months} months"
            lines.append(
                (False, f"{label}: the user says the amounts are {what}; load an annual snapshot")
            )
        else:
            said = f"{label}: unit not confirmed{look}"
            lines.append((False, wording.payroll_unit_line(said, ctx.company, file_id)))
    return lines


def inputs(ctx: Any) -> dict[str, Any]:
    """G1's payroll input: each loaded payroll file's unit confirmation (the files themselves are
    in the source files input)."""
    return {
        "payroll units": [
            [file_id, unit, *([months] if months is not None else [])]
            for file_id, unit, months in ctx.con.execute(
                "SELECT u.file_id, u.unit, u.months FROM payroll_units u "
                "JOIN source_files s USING (file_id) "
                "WHERE s.status = 'loaded' AND s.engagement_id = ? ORDER BY u.file_id",
                [ctx.engagement["engagement_id"]],
            ).fetchall()
        ]
    }

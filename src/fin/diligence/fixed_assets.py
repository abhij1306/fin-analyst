"""Fixed-asset register (SPEC-22 item 10, docs/product.md D3): rows of `fin ingest <co> <file>
--kind fixed_assets`, the summary, and the rate change finding.

A register lists the assets of one period (header line "1-Apr-2024 to 31-Mar-2025"), read with a
column profile (`templates/profiles/fixed_asset_register.toml`, `fin.extract.ledger`); the profile
is the only place its headings are named. Its period is read like a trial balance's (an annual
period of the engagement or exactly its stub, E808), and a later file of the period supersedes the
earlier (`fin.diligence.sources`). Every cell is kept as filed: a blank amount is NULL, never 0;
the rate is the number the register prints (per cent in the shipped profile). A row with other
cells but no asset id or class is left out, and a date or amount that cannot be read is stored
blank: each is a finding (`fin.unread`).

`rate_findings`: a class whose rates or useful lives differ from the previous loaded register
that has the class (SPEC-22: "between two loaded years"; the finding names both periods) is a
finding (`fa_rate_change`) on the later file; rows kept as filed.
"""

from datetime import date
from decimal import Decimal
from typing import Any

import duckdb

from fin.audit.logger import Run
from fin.diligence.loading import clean_text
from fin.diligence.payroll import NOT_STATED, money, read
from fin.extract.ledger import SheetRow, Table, number, parse_date
from fin.extract.profiles import Profile, norm
from fin.findings import record
from fin.unread import Unreadable, left_out, no_rows

CHECK = "fa_rate_change"
AMOUNTS = ("opening_cost", "additions", "disposals", "depreciation", "accumulated")
TERMS = ("rate", "useful_life")
COLUMNS = (
    'file_id, sheet, "row", asset_id, description, asset_class, put_to_use, opening_cost, '
    "additions, disposals, depreciation, accumulated, rate, useful_life, run_id"
)


def _day(value: Any, profile: Profile, where: str) -> date | None:
    if clean_text(value) is None:
        return None
    found = parse_date(value, profile, where)
    if found is None:
        raise Unreadable(
            f"{where}: {str(value).strip()!r} is not a date (profile {profile.name} reads "
            f"{profile.formats})"
        )
    return found


def _term(value: Any, _profile: Profile, where: str) -> Decimal | None:
    if value is None or norm(value) in NOT_STATED:
        return None
    return number(value, where)


def _is_total(r: SheetRow, profile: Profile) -> bool:
    return r.is_named(profile.skip) or any(
        isinstance(v, str) and norm(v) in profile.skip for v in r.cells.values()
    )


def _row(r: SheetRow, file: dict[str, Any], run_id: str, profile: Profile) -> list[Any] | None:
    """The row's values; None when it has no asset id or class (left out, noted)."""
    cells = r.cells
    where = f"{file['file_name']} {r.sheet}!row {r.row}"
    asset_id, asset_class = clean_text(cells.get("asset_id")), clean_text(cells.get("asset_class"))
    if asset_id is None or asset_class is None:
        what = "asset id" if asset_id is None else "asset class"
        left_out(r.sheet, r.row, f"{where}: no {what}", cells)
        return None
    return [
        file["file_id"],
        r.sheet,
        r.row,
        asset_id,
        clean_text(cells.get("description")),
        asset_class,
        read(cells, "put_to_use", _day, profile, where),
        *(read(cells, f, money, profile, where) for f in AMOUNTS),
        *(read(cells, f, _term, profile, where) for f in TERMS),
        run_id,
    ]


def rows(table: Table, file: dict[str, Any], run_id: str) -> list[list[Any]]:
    """The `fixed_asset_lines` values (`COLUMNS`) of the table's rows. A row with no asset id or
    class is left out, a date or amount that does not parse is blank (each noted)."""
    profile = table.profile
    found = (_row(r, file, run_id, profile) for r in table.rows if not _is_total(r, profile))
    out = [row for row in found if row is not None]
    if not out:
        no_rows(file["file_name"], "asset row")
    return out


def summary(con: duckdb.DuckDBPyConnection, file: dict[str, Any]) -> list[str]:
    """What to show after a load: assets, classes and the blank amounts (NULL, not 0)."""
    row = con.execute(
        "SELECT count(*), count(DISTINCT asset_class), count(*) FILTER (WHERE opening_cost IS "
        "NULL OR additions IS NULL OR depreciation IS NULL OR accumulated IS NULL) "
        "FROM fixed_asset_lines WHERE file_id = ?",
        [file["file_id"]],
    ).fetchall()
    count, classes, blank = row[0]
    lines = [f"fixed-asset register {file['period']}: {count} assets in {classes} classes"]
    if blank:
        lines.append(
            f"{blank} assets have a blank opening cost, additions, depreciation or accumulated "
            "depreciation (not known, not counted as 0)"
        )
    return lines


RATES_SQL = """
WITH loaded AS (
    SELECT file_id, file_name, period, period_end FROM source_files
    WHERE kind = 'fixed_assets' AND status = 'loaded' AND engagement_id = ?
),
terms AS (
    SELECT f.file_id, f.file_name, f.period, f.period_end, l.asset_class,
        string_agg(DISTINCT plain_number(l.rate), ', ' ORDER BY plain_number(l.rate)) AS rates,
        string_agg(DISTINCT plain_number(l.useful_life), ', '
            ORDER BY plain_number(l.useful_life)) AS lives,
        min(l.sheet || '!' || l."row") AS source
    FROM fixed_asset_lines l JOIN loaded f USING (file_id)
    GROUP BY ALL
),
paired AS (
    SELECT t.*, lag(t.file_name) OVER w AS was_file, lag(t.period) OVER w AS was_period,
        lag(t.rates) OVER w AS was_rates, lag(t.lives) OVER w AS was_lives,
        lag(t.source) OVER w AS was_source
    FROM terms t
    WINDOW w AS (PARTITION BY t.asset_class ORDER BY t.period_end)
)
SELECT file_id, file_name, period, asset_class, rates, lives, source, was_file, was_period,
    was_rates, was_lives, was_source
FROM paired
WHERE was_file IS NOT NULL
    AND (rates IS DISTINCT FROM was_rates OR lives IS DISTINCT FROM was_lives)
ORDER BY period, asset_class
"""


def _shown(text: str | None) -> str:
    return text if text is not None else "blank"


def _finding(r: dict[str, Any]) -> dict[str, Any]:
    changed = []
    if r["rates"] != r["was_rates"]:
        changed.append(f"rate {_shown(r['was_rates'])} in {r['was_period']}, "
                       f"{_shown(r['rates'])} in {r['period']}")  # fmt: skip
    if r["lives"] != r["was_lives"]:
        changed.append(f"useful life {_shown(r['was_lives'])} in {r['was_period']}, "
                       f"{_shown(r['lives'])} in {r['period']}")  # fmt: skip
    return {
        "file_name": r["file_name"],
        "check_name": CHECK,
        "finding": "rate_change",
        "statement": "fixed_asset_register",
        "period": r["period"],
        "label": r["asset_class"],
        "fin_printed": f"rate {_shown(r['rates'])}; useful life {_shown(r['lives'])}",
        "other_printed": f"rate {_shown(r['was_rates'])}; useful life {_shown(r['was_lives'])}",
        "fin_source": r["source"],
        "other_file": r["was_file"],
        "other_source": r["was_source"],
        "message": (
            f"fixed-asset class {r['asset_class']!r}: " + "; ".join(changed)
            + "; rows kept as filed"
        ),
    }  # fmt: skip


def rate_findings(
    run: Run, company: str, con: duckdb.DuckDBPyConnection, engagement_id: int
) -> list[str]:
    """Record the rate change findings over every loaded register of the engagement (each on the
    later file of its pair); the lines to show."""
    result = con.execute(RATES_SQL, [engagement_id])
    columns = [c[0] for c in result.description]
    found = [dict(zip(columns, row, strict=True)) for row in result.fetchall()]
    files = con.execute(
        "SELECT file_id FROM source_files WHERE kind = 'fixed_assets' AND status = 'loaded' "
        "AND engagement_id = ?",
        [engagement_id],
    ).fetchall()
    for (file_id,) in files:
        mine = [_finding(r) for r in found if r["file_id"] == file_id]
        where = f"file_id = ? AND check_name = '{CHECK}'"
        record(run, company, con, mine, where, [file_id], file_id)
    if not found:
        return []
    return [
        f"{len(found)} asset classes changed their rate or useful life between two registers "
        f"(rows kept as filed; findings, not failures): `fin findings list {company}`"
    ]

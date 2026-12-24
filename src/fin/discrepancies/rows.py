"""Reading `discrepancies` for `fin discrepancies`, the export sheet and the Differences tab:
ranked by the size of the difference, every amount converted to the display unit in SQL
(`display_value`), each queryable row's run checked for data changed since it ran (`stale`). The
rows are read once per state of the company database and of what they read outside it (the
dictionary's account tree, and the playbook and shared saved checks a run's current hash reads:
`fin.diligence.gates.outside`), so a second request reads them back (`fin.db.conn.remembered`).
The text and the tree only arrange what SQL returned."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import DependencyMissing
from fin.config import Display
from fin.db.conn import connect, no_company_message, remembered
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import require_open
from fin.diligence.gates import outside
from fin.discrepancies.view import add_view
from fin.display import display_settings, money, number, sql_params
from fin.output.listed import brief, fitting
from fin.paths import company_db_path
from fin.statements import add_view as add_statement_view

SHOWN = ("left_amount", "right_amount", "difference", "explained", "unexplained", "threshold")

_ROWS_SQL = """
SELECT d.*, {shown} FROM discrepancies d
WHERE ($level IS NULL OR d.level = $level) AND (NOT $over OR d.over_threshold)
AND ($name IS NULL OR d.reconciliation = $name)
ORDER BY abs(d.difference) DESC NULLS LAST, d.item_id NULLS LAST, d.value_id
""".format(
    shown=", ".join(
        (
            f"CASE WHEN d.currency IS NULL THEN display_value(d.{c}, $per_unit, $decimals) END"
            if c in ("left_amount", "right_amount")
            else f"display_value(d.{c}, $per_unit, $decimals)"
        )
        + f" AS {c}_shown"
        for c in SHOWN
    )
)


def discrepancy_rows(
    root: Path,
    company: str,
    level: str | None = None,
    over: bool = False,
    display: Display | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """{"rows": the differences of the open engagement (at `level`, only those over the
    threshold with `over`, only those of the reconciliation `name`), ranked by amount, "display":
    the display settings}. E001 without a company database; E803 without an open engagement."""
    db = company_db_path(root, company)
    if not db.is_file():
        raise DependencyMissing(no_company_message(company))
    display = display or display_settings(root, company)
    params = {"level": level, "over": over, "name": name, **sql_params(display)}
    with connect(db) as con:
        engagement = require_open(con, company)
        key = ("discrepancies", repr(sorted(params.items())), outside(root))
        rows = remembered(con, key, lambda: _rows(con, root, company, engagement, params))
    return {"rows": rows, "display": display, "engagement_id": engagement["engagement_id"]}


def _rows(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    engagement: dict[str, Any],
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """The view's rows, each marked `stale` when its run's data changed since it ran; a stale row
    is not `queryable`."""
    add_statement_view(con, root)
    add_view(con)
    rows = fetch_dicts(con, _ROWS_SQL, params)
    stale = _stale(con, root, company, engagement, {r["recon_id"] for r in rows if r["queryable"]})
    for row in rows:
        row["stale"] = row["recon_id"] in stale
        row["queryable"] = row["queryable"] and not row["stale"]
    return rows


def _stale(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    engagement: dict[str, Any],
    recon_ids: set[int | None],
) -> set[int]:
    """The runs among `recon_ids` whose data changed since they ran (`fin.reconcile.current_hash`,
    the check `fin query raise --items` makes)."""
    from fin.reconcile import current_hash, periods_of

    runs = con.execute(
        "SELECT recon_id, name, period, input_hash FROM recon_runs "
        "WHERE list_contains(?, recon_id) ORDER BY recon_id",
        [sorted(r for r in recon_ids if r is not None)],
    ).fetchall()
    periods = periods_of(engagement)
    return {
        recon_id
        for recon_id, name, period, stored in runs
        if period in periods
        and current_hash(con, root, company, engagement, name, period) != stored
    }


def amount(row: dict[str, Any], column: str, display: Display) -> str:
    """A shown amount as text; a foreign-currency side in its currency, as stored."""
    if column in ("left_amount", "right_amount") and row["currency"] and row[column] is not None:
        return f"{row['currency']} {row[column]:,.2f}"
    return number(row[f"{column}_shown"], display, blank="n/a")


def query_text(row: dict[str, Any]) -> str:
    """The row's query (#4 draft), whether one can be raised, or nothing."""
    if row["query_id"] is not None:
        return f"query #{row['query_id']} {row['query_status']}"
    if row["stale"]:
        return "data changed since it was reconciled: run `fin reconcile` again to query it"
    return "can be queried" if row["queryable"] else ""


def describe(row: dict[str, Any], display: Display) -> str:
    """One row as a line of text."""
    under = f" (under #{row['parent_id']})" if row["parent_id"] is not None else ""
    what = row["label"] or row["kind"]
    text = (
        f"#{row['row_id']} {row['level']} {row['period']} {row['key']}{under}: {what}, "
        f"{row['left_name']} {amount(row, 'left_amount', display)}, {row['right_name']} "
        f"{amount(row, 'right_amount', display)}, difference {amount(row, 'difference', display)}"
    )
    if row["children"]:
        text += (
            f"; explained by {row['children']} lines below "
            f"{amount(row, 'explained', display)}, unexplained "
            f"{amount(row, 'unexplained', display)}"
        )
    marks = [
        "over the threshold" if row["over_threshold"] else "",
        "no rupee value" if row["difference"] is None else "",
        query_text(row),
    ]
    return text + "".join(f"; {m}" for m in marks if m)


def _row_text(row: dict[str, Any], display: Display) -> str:
    """A row with its two sources and note, a line each."""
    out = [describe(row, display)]
    for side in ("left", "right"):
        if row[f"{side}_source"]:
            out.append(f"    {row[f'{side}_name']}: {row[f'{side}_source']}")
    if row["note"]:
        out.append(f"    {row['note']}")
    return "\n".join(out)


def summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows (largest first) counted per reconciliation, period, level and kind (a row
    and the rows under it are apart): how many, their rupees without signs (None when none has
    any), how many have no rupee value and are not in them, how many can be queried, and the
    largest."""
    found: dict[tuple[str, ...], dict[str, Any]] = {}
    for row in rows:
        name = row["reconciliation"] or "reference"
        kind = row["label"] or row["kind"]
        one = found.setdefault(
            (name, row["period"], row["level"], kind),
            {"reconciliation": name, "period": row["period"], "level": row["level"]}
            | {
                "kind": kind,
                "count": 0,
                "total_inr": None,
                "no_rupee_value": 0,
                "can_query": 0,
                "largest": row["row_id"],
            },
        )
        one["count"] += 1
        if row["difference"] is None:
            one["no_rupee_value"] += 1
        else:
            one["total_inr"] = (one["total_inr"] or Decimal(0)) + abs(row["difference"])
        one["can_query"] += bool(row["queryable"])
    return [found[key] for key in sorted(found)]


def long(result: dict[str, Any]) -> bool:
    """Whether the rows do not fit a chat, so that `summary` is what to print first."""
    texts = [_row_text(row, result["display"]) for row in result["rows"]]
    return fitting(texts) < len(texts)


def format_summary(company: str, result: dict[str, Any]) -> str:
    out = [
        f"{company}: {len(result['rows'])} differences, by reconciliation, period, level and kind"
    ]
    for x in summary(result["rows"]):
        ask = f", {x['can_query']} can be queried" if x["can_query"] else ""
        if x["no_rupee_value"]:
            ask = f" ({x['no_rupee_value']} with no rupee value not in it){ask}"
        kind = x["kind"].replace("_", " ")
        out.append(
            f"{x['reconciliation']} {x['period']} {x['level']} {kind}: {x['count']}, "
            f"{money(x['total_inr'], result['display'])}{ask}; largest #{x['largest']}"
        )
    out.append(
        f"the rows, largest first: `fin discrepancies {company} --name <reconciliation>`, or "
        "--level, --over-threshold, --full"
    )
    return "\n".join(out)


def format_rows(company: str, result: dict[str, Any], full: bool = True) -> str:
    """Plain text: a heading, then each row with its two sources and note; without `full`, the
    largest rows that fit (`fin.output.listed.brief`)."""
    display, rows = result["display"], result["rows"]
    if not rows:
        return (
            f"{company}: no differences in the latest reconciliations (run `fin reconcile "
            f"{company}` first)"
        )
    out = [f"{company}: {len(rows)} differences, ranked by amount ({display.unit_label})"]
    texts = [_row_text(row, display) for row in rows]
    out += (
        texts
        if full
        else brief(texts, "`--full`, or --name, --level and --over-threshold for fewer")
    )
    if any(row["queryable"] and row["item_id"] is not None for row in rows):
        out.append(
            f"Rows marked 'can be queried' go to one query per period: `fin query raise {company} "
            "--items <ids> --question ...` (the user approves it)."
        )
    if any(row["queryable"] and row["value_id"] is not None for row in rows):
        out.append(
            f"A ref-<n> row goes to a query with `fin reference query {company} <n> --question "
            "...` (the user approves it)."
        )
    return "\n".join(out)


def tree(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows as nodes ({"row", "children"}), roots first, each level in the rows' order. A
    row whose parent is not among the rows is a root."""
    nodes = {row["row_id"]: {"row": row, "children": []} for row in rows}
    roots = []
    for row in rows:
        parent = nodes.get(str(row["parent_id"])) if row["parent_id"] is not None else None
        (parent["children"] if parent else roots).append(nodes[row["row_id"]])
    return roots

"""sales_vs_purchases (SPEC-22 item 5): every core sales line of a period against the purchases
it resold, matched by Purchase Id or, without one, by the sales invoice the purchase names (view
`register_links`). Not a gate G2 input (`fin.reconcile.NOT_GATED`).

The match and the cost of each line are SQL (view `sales_purchase_match`,
db/schema/diligence_margins.sql): a purchase (the lines of one link added up) is counted once;
when it is linked to several sales lines it is shared over them in proportion to their
Amount in Rs, each share rounded once on the running total, so the shares add up to the purchase.
Left is sales, right is the purchase cost; the difference is the transaction margin. Lines, per
period:

- coverage `matched sales`: core sales against matched sales; the note gives the coverage and the
  transaction margin (view `margin_by`); a roll-up, listed;
- coverage `no purchase: <class>`: core sales with no purchase, per revenue class. Own services
  and goods (own_service, one_time, incentive, manufactured) expect none; a product with
  no class yet is not known (`fin map products`); a roll-up, listed;
- match: one per matched sales line, kind matched, naming what links them and its share; never
  queried;
- invoice: a resale or hardware invoice with no purchase (no Purchase Id, or one on no purchase
  line, and no purchase names the invoice), left_only: at or above the threshold it can be raised
  (`fin query raise --items`).

A period whose sales have no Purchase Id and are named by no purchase (a manufacturer's) has one
coverage line that says so (`base.NOT_TESTED`): nothing links a sale to a purchase, so none is
called missing.

Nothing here changes company data; a sales line with no purchase is the company's to explain.
"""

from collections import Counter, defaultdict
from typing import Any

import duckdb

from fin.audit.errors import ReconCannotRun
from fin.db.conn import remembered
from fin.db.rows import fetch_dicts
from fin.diligence.engagement import rupees
from fin.reconcile.base import NOT_TESTED, Computed, count_text, make_line, rows_text

NAME = "sales_vs_purchases"
SEGMENT = "core"
RESOLD = ("resale", "hardware")
OWN = ("own_service", "one_time", "incentive", "manufactured")
LINES = (
    "SELECT * FROM sales_purchase_match WHERE engagement_id = ? AND segment = ? "
    'ORDER BY file_id, sheet, "row"'
)


def _purchases(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[Any]:
    return con.execute(
        'SELECT k.link, f.file_id, f.file_name, r.sheet, r."row" FROM register_lines r '
        "JOIN source_files f USING (file_id) LEFT JOIN register_links k ON k.side = 'purchase' "
        'AND k.file_id = r.file_id AND k.sheet = r.sheet AND k."row" = r."row" '
        "WHERE f.engagement_id = ? AND f.status = 'loaded' "
        "AND r.kind = 'purchase' ORDER BY f.file_id, r.sheet, r.\"row\"",
        [engagement_id],
    ).fetchall()


def _sales(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> list[dict[str, Any]]:
    """The period's core sales lines; every period's are read in one query once per state of the
    database (`remembered`), and only read."""
    return _by_period(con, "sales", engagement_id).get(period, [])


def _by_period(con: duckdb.DuckDBPyConnection, what: str, engagement_id: int) -> dict[str, Any]:
    return remembered(
        con, (what, engagement_id), lambda: _READS[what](con, engagement_id), shared=True
    )


def _all_sales(con: duckdb.DuckDBPyConnection, engagement_id: int) -> dict[str, Any]:
    found: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in fetch_dicts(con, LINES, [engagement_id, SEGMENT]):
        found[row["period"]].append(row)
    return dict(found)


def _all_summaries(con: duckdb.DuckDBPyConnection, engagement_id: int) -> dict[str, Any]:
    rows = fetch_dicts(
        con,
        "SELECT * FROM margin_by WHERE engagement_id = ? AND segment = ? AND level = 'segment'",
        [engagement_id, SEGMENT],
    )
    return {row["period"]: row for row in rows}


def _all_classes(con: duckdb.DuckDBPyConnection, engagement_id: int) -> dict[str, Any]:
    found: dict[str, list[Any]] = defaultdict(list)
    for period, *row in con.execute(
        "SELECT period, class, CAST(sum(amount_inr) AS DECIMAL(38, 2)), count(*), "
        "count(*) FILTER (WHERE class_status = 'proposed') FROM sales_purchase_match "
        "WHERE engagement_id = ? AND segment = ? AND NOT matched GROUP BY period, class "
        "ORDER BY period, class",
        [engagement_id, SEGMENT],
    ).fetchall():
        found[period].append(tuple(row))
    return dict(found)


_READS = {"sales": _all_sales, "summaries": _all_summaries, "classes": _all_classes}


def applies(con: duckdb.DuckDBPyConnection, engagement: dict[str, Any], period: str) -> bool:
    """The period has core sales register lines and a purchase register is loaded."""
    eid = engagement["engagement_id"]
    return bool(_sales(con, eid, period)) and bool(_purchases(con, eid))


def _summary(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> dict[str, Any]:
    return _by_period(con, "summaries", engagement_id)[period]


def _coverage_line(summary: dict[str, Any], source: str | None) -> dict[str, Any]:
    margin = (
        "no line matched, so no transaction margin"
        if summary["matched_cost"] is None
        else f"transaction margin {rupees(summary['transaction_margin'])} "
        f"({_pct(summary['transaction_margin_share'])} of matched sales)"
    )
    return make_line(
        "coverage",
        "matched sales",
        summary["revenue"],
        summary["matched_revenue"],
        source,
        None,
        note=f"coverage {_pct(summary['coverage'])} ({summary['matched_lines']} of "
        f"{summary['lines']} lines matched to a purchase); {margin}",
    )


def _pct(value: Any) -> str:
    return "-" if value is None else f"{value:.2%}"


def _class_lines(con: duckdb.DuckDBPyConnection, engagement_id: int, period: str) -> list[Any]:
    rows = _by_period(con, "classes", engagement_id).get(period, [])
    lines = []
    for klass, amount, count, proposed in rows:
        if klass in OWN:
            note = f"{count} lines of an own service: no purchase expected"
        elif klass in RESOLD:
            note = f"{count} lines resold with no purchase: each invoice is listed"
        else:
            note = (
                f"{count} lines of products with no class: own service or resale is not known "
                "(`fin map products`)"
            )
        if proposed:
            note += f"; {proposed} on a proposed class (provisional, inference until confirmed)"
        lines.append(
            make_line("coverage", f"no purchase: {klass}", amount, None, None, None, note=note)
        )
    return lines


def _match_line(sale: dict[str, Any], purchases: dict[str, list[Any]]) -> dict[str, Any]:
    by_id = sale["linked_by"] == "Purchase Id"
    named = f"Purchase Id {sale['purchase_id']}" if by_id else "the purchase names this invoice"
    if sale["sharing_lines"] > 1:
        share = (
            f"{_pct(sale['share_of_purchase'])} of the purchase {rupees(sale['purchase_cost'])} "
            f"shared over {sale['sharing_lines']} sales lines by Amount in Rs"
        )
    else:
        share = f"the purchase {rupees(sale['purchase_cost'])}"
    line = make_line(
        "match",
        f"{sale['invoice_no']} ({sale['sheet']}!{sale['row']})",
        sale["amount_inr"],
        sale["cost_share"],
        rows_text([(sale["file_name"], sale["sheet"], sale["row"])]),
        rows_text(purchases.get(sale["link"], [])),
        kind="matched",
        note=f"{named}: {share}; class {sale['class']}",
    )
    line["party"] = sale["customer"]
    line["needs_query"] = False
    return line


def _unmatched_lines(sales: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One left_only line per resale or hardware invoice with no purchase."""
    groups: dict[tuple[str, str | None], list[dict[str, Any]]] = defaultdict(list)
    for sale in sales:
        if not sale["matched"] and sale["class"] in RESOLD:
            groups[(sale["invoice_no"], sale["customer"])].append(sale)
    lines = []
    for (number, customer), group in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1] or "")):
        ids = sorted({s["purchase_id"] for s in group if s["purchase_id"]})
        why = (
            f"Purchase Id {', '.join(ids)} is on no purchase register line"
            if ids
            else "no Purchase Id"
        )
        products = ", ".join(sorted({f"{s['product']} ({s['class']})" for s in group}))
        amount = group[0]["amount_inr"]
        for sale in group[1:]:
            amount += sale["amount_inr"]
        line = make_line(
            "invoice",
            str(number),
            amount,
            None,
            rows_text([(s["file_name"], s["sheet"], s["row"]) for s in group]),
            None,
            note=f"resold with no purchase: {why}; {products}",
        )
        line["party"] = customer
        lines.append(line)
    return lines


def compute(
    con: duckdb.DuckDBPyConnection, company: str, engagement: dict[str, Any], period: str
) -> Computed:
    """The period's match. E840 when no purchase register or no core sales line of the period is
    loaded."""
    eid = engagement["engagement_id"]
    purchase_rows = _purchases(con, eid)
    if not purchase_rows:
        raise ReconCannotRun(
            f"{company} {period}: no loaded purchase register line to match sales to "
            f"(`fin ingest {company} <file> --kind registers`); nothing recorded"
        )
    sales = _sales(con, eid, period)
    if not sales:
        raise ReconCannotRun(
            f"{company} {period}: no core sales register line in the period (`fin ingest "
            f"{company} <file> --kind registers`); nothing recorded"
        )
    purchases: dict[str, list[Any]] = defaultdict(list)
    for link, _, file_name, sheet, row in purchase_rows:
        if link is not None:
            purchases[link].append((file_name, sheet, row))
    source = count_text(Counter((s["file_name"], s["sheet"]) for s in sales))
    files = min(s["file_id"] for s in sales), min(row[1] for row in purchase_rows)
    if not any(s["purchase_id"] or s["link"] for s in sales):
        note = "not tested: no Purchase Id on the sales and no purchase names a sales invoice"
        kind = "not_reconciled"
        line = make_line("coverage", NOT_TESTED, None, None, source, None, kind=kind, note=note)
        return Computed([line], *files)
    lines = [
        _coverage_line(_summary(con, eid, period), source),
        *_class_lines(con, eid, period),
        *(_match_line(s, purchases) for s in sales if s["matched"]),
        *_unmatched_lines(sales),
    ]
    return Computed(lines, *files)

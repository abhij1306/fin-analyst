"""Open items of the open engagement (owner decision 1, 2026-11-30: gate G4 removed, its checklist
kept as a list that never blocks): what still waits for the user, shown by `fin engagement status`
and on the Engagement screen (`items`, one function both call). Nothing here refuses a command.

- proposed adjustments (the user accepts or rejects them);
- accepted adjustments whose evidence is withdrawn: no source reference, and the query is
  withdrawn or the finding resolved or superseded (`NO_LIVE_EVIDENCE`). They still apply in the
  bridge, which marks them (`EVIDENCE_STATUS`); accepting one is refused (E805,
  fin.diligence.adjustments);
- FDD proposals the user decides: proposed net debt items, draft FDD findings, proposed net debt
  classes, tax classes and related party links.
"""

from typing import Any

import duckdb

NO_LIVE_EVIDENCE = (
    "coalesce(a.source_ref, '') = '' "
    "AND NOT EXISTS (SELECT 1 FROM accountant_queries q WHERE q.query_id = a.query_id "
    "AND q.status <> 'withdrawn') "
    "AND NOT EXISTS (SELECT 1 FROM findings f WHERE f.finding_id = a.finding_id "
    "AND f.status IN ('open', 'accepted'))"
)
EVIDENCE_STATUS = (
    f"CASE WHEN a.status <> 'accepted' THEN NULL WHEN {NO_LIVE_EVIDENCE} THEN 'withdrawn' "
    "ELSE 'live' END"
)
"""SQL over `adjustments a`: an accepted adjustment's evidence status, 'live' or 'withdrawn' (NULL
for one that is not accepted)."""

_CHECKS = (
    (
        "proposed adjustments",
        "SELECT adj_id FROM adjustments WHERE engagement_id = ? AND status = 'proposed' "
        "ORDER BY adj_id",
        "the user accepts or rejects them: `fin adjust list {co} --status proposed`",
    ),
    (
        "accepted adjustments whose evidence is withdrawn",
        "SELECT adj_id FROM adjustments a WHERE engagement_id = ? AND status = 'accepted' "
        f"AND {NO_LIVE_EVIDENCE} ORDER BY adj_id",
        "they still apply; a withdrawn query or a resolved or superseded finding is not "
        "evidence: `fin adjust list {co} --status accepted`",
    ),
    (
        "proposed net debt items",
        "SELECT item_id FROM netdebt_items WHERE engagement_id = ? AND status = 'proposed' "
        "ORDER BY item_id",
        "the user decides them: `fin netdebt item list {co}`",
    ),
    (
        "draft FDD findings",
        "SELECT finding_id FROM fdd_findings WHERE engagement_id = ? AND status = 'draft' "
        "ORDER BY finding_id",
        "the user marks them final or drops them: `fin fdd finding list {co}`",
    ),
    (
        "proposed net debt classes",
        "SELECT class_id FROM netdebt_classes WHERE status = 'proposed' AND ? IS NOT NULL "
        "ORDER BY class_id",
        "the user decides them: `fin review list {co} --netdebt`",
    ),
    (
        "proposed tax classes",
        "SELECT tax_ledger_id FROM tax_ledgers WHERE status = 'proposed' AND ? IS NOT NULL "
        "ORDER BY tax_ledger_id",
        "the user decides them: `fin review list {co} --tax`",
    ),
    (
        "proposed related party links",
        "SELECT link_id FROM related_party_links WHERE engagement_id = ? AND status = 'proposed' "
        "ORDER BY link_id",
        "the user decides them: `fin review list {co} --related`",
    ),
)


def items(con: duckdb.DuckDBPyConnection, company: str, engagement_id: int) -> list[str]:
    """One line per kind of open item that has any, in the order above; [] when nothing waits."""
    out = []
    for what, sql, where in _CHECKS:
        found = con.execute(sql, [engagement_id]).fetchall()
        if found:
            ids = ", ".join(f"#{row[0]}" for row in found)
            out.append(f"{what}: {ids} ({where.format(co=company)})")
    return out


def format_items(lines: list[str], indent: str = "  ") -> list[str]:
    """The text lines of `fin engagement status`: a heading, then one line per open item."""
    if not lines:
        return [f"{indent}open items: none"]
    return [f"{indent}open items (they never block a command):"] + [
        f"{indent}  - {line}" for line in lines
    ]


def evidence_withdrawn(con: duckdb.DuckDBPyConnection, engagement_id: int) -> list[Any]:
    """The ids of the engagement's accepted adjustments whose evidence is withdrawn."""
    return [row[0] for row in con.execute(_CHECKS[1][1], [engagement_id]).fetchall()]

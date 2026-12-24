"""Which flags come first: those that name a related party (`related`), then the largest amounts.

A flag names a related party when its party, ledger, reason or bank remarks hold a disclosed one
(by name, or a director's surname), a matched ledger or register party, or a possible related party
of a vendor or customer list (`fin.disclosures.possible`). It orders the flags; it changes none.
"""

from typing import Any

import duckdb

from fin.disclosures.possible import Related, pointing

REMARKS = 'SELECT file_id, sheet, "row", remarks FROM bank_lines WHERE remarks IS NOT NULL'


def related(
    con: duckdb.DuckDBPyConnection, engagement_id: int, flags: list[dict[str, Any]]
) -> dict[int, str]:
    """flag_id -> the related party the flag names."""
    parties = Related(con, engagement_id)
    for row in pointing(con, engagement_id):
        if row["name"]:
            parties.add(row["name"], row["party"])
    pattern = parties.matcher()
    if pattern is None:
        return {}
    bank = {
        (r[0], r[1], r[2]): r[3]
        for r in con.execute(
            f"{REMARKS} AND file_id IN (SELECT unnest(?::INTEGER[]))",
            [list({f["file_id"] for f in flags if f["file_id"] is not None})],
        ).fetchall()
    }
    out = {}
    for f in flags:
        remarks = bank.get((f["file_id"], f["sheet"], f["row"]))
        text = " | ".join(filter(None, [f["party"], f["ledger"], f["reason"], remarks]))
        party = parties.find(text, pattern)
        if party:
            out[f["flag_id"]] = party
    return out

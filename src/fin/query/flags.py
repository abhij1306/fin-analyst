"""What an answer must say about documents outside it: `fin sql` adds a flag for each held document
that covers a period the statement figures in the result are for."""

import re
from pathlib import Path
from typing import Any

from fin.db.conn import connect
from fin.db.reach import reached, words
from fin.db.rows import fetch_dicts
from fin.paths import company_db_path

FIGURES = frozenset({"facts", "document_facts", "standard_statements"})
_PERIOD = re.compile(r"\bFY\d\d\w?(?:-\w+)?\b")
_RANGE = re.compile(r"\bbetween\b|\blike\b|[<>]", re.IGNORECASE)
_HELD = """
SELECT d.doc_id, d.file_name, coalesce(d.basis, 'basis not stated') AS basis,
    (SELECT list(DISTINCT f.period ORDER BY f.period) FROM facts f WHERE f.doc_id = d.doc_id)
        AS periods,
    (SELECT count(*) FROM findings o WHERE o.doc_id = d.doc_id AND o.status = 'open') AS findings
FROM documents d WHERE d.status = 'held' ORDER BY d.doc_id
"""


def held_flags(root: Path, company: str, sql: str, rows: list[dict[str, Any]]) -> list[str]:
    """A line per held document with figures for a period the result or its SQL names (every one
    when they name none, or the result names none and the SQL gives a range); none for a
    query that reads no statement figures."""
    with connect(company_db_path(root, company)) as con:
        held = fetch_dicts(con, _HELD)
        if not held or not FIGURES & reached(con, words(sql)):
            return []
    named = {
        period
        for row in rows
        for value in row.values()
        if isinstance(value, str)
        for period in _PERIOD.findall(value)
    }
    if named or not _RANGE.search(sql):
        named.update(_PERIOD.findall(sql))
    flags = []
    for d in held:
        covered = [p for p in d["periods"] or [] if not named or p in named]
        if covered:
            flags.append(
                f"document {d['doc_id']} {d['file_name']} ({d['basis']}) is held, so the current "
                f"figures leave it out: it covers {', '.join(covered)}; "
                f"{d['findings']} open findings "
                f"(`fin findings list {company}`)"
            )
    return flags

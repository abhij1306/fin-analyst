"""The report's "Forensic tests" section (SPEC-21, docs/product.md F8): what the forensic tests
of SPEC-18 to 20 found, as the user's decisions carried it.

- one table of the tests with the flags at or above the threshold per period, or that the test is
  stale, had too few entries, cannot run or has not run (`fin forensic status` says what it needs);
  no score, rating or "risk" word;
- one table of the `TOP` first flags at or above the threshold, those naming a related party first,
  then the largest amounts (`fin forensic flags` has all); flags alike but for the row are one line;
  each has its source; a party is its token, a ledger as filed;
- the queries raised on flags with their status, and the forensic findings (final ones; drafts
  only with --drafts, as the key findings);
- with no forensic run, the section says so; it is never left out.

Read on the report's connection for its latest engagement; every amount was computed in SQL
(`fin.forensic.status`); the counts are of the flags read.
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.config import Display
from fin.db.rows import fetch_dicts
from fin.fdd.finding_flags import AREA, flag_text
from fin.forensic.status import flag_rows, status_rows
from fin.report.dd_tables import _label, _m
from fin.report.tables import table

TOP = 10

QUERIES = """
SELECT q.query_id, q.period, q.status, q.amount, q.question, count(*) AS flags
FROM accountant_queries q JOIN forensic_flag_queries l USING (query_id)
WHERE q.engagement_id = ?
GROUP BY q.query_id, q.period, q.status, q.amount, q.question
ORDER BY q.query_id
"""


def collect(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    company: str,
    engagement: dict[str, Any],
    fdd_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    """The section's data. `fdd_findings`: the report's findings (final, or with drafts)."""
    rows = status_rows(con, root, company, engagement)
    over = [f for f in flag_rows(con, root, company, engagement) if f["over_threshold"]]
    return {
        "company": company,
        "ran": any(r["outcome"] is not None for r in rows),
        "tests": rows,
        "flags": _alike(over)[:TOP],
        "flagged": len(over),
        "flagged_tests": len({f["test"] for f in over}),
        "related": sum(f["related"] is not None for f in over),
        "queries": fetch_dicts(con, QUERIES, [engagement["engagement_id"]]),
        "findings": [r for r in fdd_findings if r["area"] == AREA],
    }


def section(data: dict[str, Any], unit: Display) -> str:
    """The section's Markdown under its heading."""
    forensic = data["forensic"]
    if not forensic["ran"]:
        return (
            "No forensic test has run for this engagement (`fin forensic run`). Nothing was "
            "flagged because nothing was tested."
        )
    parts = [
        "A flag is an entry for the company to explain, never a conclusion. Flags at or above the "
        "threshold, per test and period; what a test needs or left out: `fin forensic status "
        f"{forensic['company']}`.",
        _status_table(forensic, data["stub"]),
    ]
    if forensic["flags"]:
        parts.append(
            "**First flags**: those naming a related party, then the largest amounts; all "
            f"{forensic['flagged']}: `fin forensic flags {forensic['company']} --over-threshold`."
        )
        parts.append(_flag_table(forensic["flags"], data["stub"], unit))
    parts += ["**Queries raised on flags**", _queries_table(forensic, unit)]
    parts += ["**Forensic findings**", _findings_table(forensic, data["drafts"], unit)]
    return "\n\n".join(parts)


def headline(forensic: dict[str, Any]) -> str:
    """One line for the top of the document: how many flags are at or above the threshold."""
    if forensic["flagged"]:
        return (
            f"**Forensic flags at or above the threshold**: {forensic['flagged']} in "
            f"{forensic['flagged_tests']} tests, {forensic['related']} naming a related party "
            "(entries for the company to explain, under Forensic tests)."
        )
    return "" if forensic["ran"] else "No forensic test has run (`fin forensic run`)."


def _alike(flags: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The flags in order, those that differ only in their row as one (`alike`: how many)."""
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for f in flags:
        about = f["ledger"] or f["account"]
        same = about is not None and f["amount"] is not None
        said = (about, f["party"], f["amount"], f["reason"], f["query_id"])
        key = (f["test"], f["period"], *said, same or f["flag_id"])
        out.setdefault(key, {**f, "alike": 0})["alike"] += 1
    return list(out.values())


def _count(row: dict[str, Any]) -> str:
    """'3', '3 (stale)', '3 (in part)', 'too few', 'cannot run' or 'not run'."""
    if row["outcome"] is None:
        return "not run"
    short = {"too_few": "too few", "cannot_run": "cannot run"}
    text = short.get(row["outcome"]) or str(row["over_threshold"])
    if row["state"] == "stale":
        return f"{text} (stale)"
    left_out = row["outcome"] == "ran" and (row["needs"] or row["not_whole"])
    return f"{text} (in part)" if left_out else text


def _status_table(forensic: dict[str, Any], stub: str | None) -> str:
    """One row per test, one column per period."""
    periods = list(dict.fromkeys(r["period"] for r in forensic["tests"]))
    counts: dict[str, dict[str, str]] = {}
    for r in forensic["tests"]:
        counts.setdefault(f"{r['title']} ({r['test']})", {})[r["period"]] = _count(r)
    rows = [[name, *(by.get(p, "") for p in periods)] for name, by in counts.items()]
    return table(["Test", *(_label(p, stub) for p in periods)], rows, "No forensic test.")


def _flag_table(flags: list[dict[str, Any]], stub: str | None, unit: Display) -> str:
    rows = [
        [
            f"#{f['flag_id']} {f['test']}"
            + (f" and {f['alike'] - 1} alike" if f["alike"] > 1 else ""),
            _label(f["period"], stub) + (" (stale run)" if f["stale"] else ""),
            f["voucher_no"] or "",
            f["ledger"] or f["account"] or "",
            f"related: {f['related']}" if f["related"] else f["party"] or "",
            _m(f["amount"], unit) if f["amount"] is not None else "no amount",
            f["source"],
            f["reason"],
            f"#{f['query_id']} ({f['query_status']})" if f["query_id"] else "",
        ]
        for f in flags
    ]
    return table(
        [
            "Flag",
            "Period",
            "Voucher",
            "Ledger",
            "Party",
            "Amount",
            "Source",
            "Why flagged",
            "Query",
        ],
        rows,
        "",
    )


def _queries_table(forensic: dict[str, Any], unit: Display) -> str:
    rows = [
        [f"#{q['query_id']}", q["period"] or "", q["status"], str(q["flags"]),
         _m(q["amount"], unit), q["question"]]
        for q in forensic["queries"]
    ]  # fmt: skip
    return table(
        ["Query", "Period", "Status", "Flags", "Amount at issue", "Question"],
        rows,
        "No query is raised on forensic flags.",
    )


def _findings_table(forensic: dict[str, Any], drafts: bool, unit: Display) -> str:
    rows = [
        [f"#{r['finding_id']}", r["status"], r["severity"], r["title"], flag_text(r),
         _m(r["amount"], unit) if r["amount"] is not None else "none"]
        for r in forensic["findings"]
    ]  # fmt: skip
    empty = "No forensic findings yet." if drafts else "No forensic finding marked final yet."
    return table(["Finding", "Status", "Severity", "Title", "Flags", "Amount"], rows, empty)

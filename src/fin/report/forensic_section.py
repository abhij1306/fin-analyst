"""The report's "Forensic tests" section (SPEC-21, docs/product.md F8): what the forensic tests
of SPEC-18 to 20 found, as the user's decisions carried it.

- every test and period: ran (date, population, flags, flags at or above the threshold), stale,
  too few entries, cannot run (and what it needs) or not run, as `fin forensic status` says it;
  no score, rating or "risk" word;
- per test, its flags at or above the threshold, largest amount first (a voucher gap, with none,
  last), at most `TOP`, with the rest counted (all of them in `fin forensic flags`), each with
  its source; a party is its token, a ledger as filed;
- the queries raised on flags with their status, and the forensic findings (final ones; drafts
  only with --drafts, as the key findings);
- with no forensic run, the section says so; it is never left out.

Read on the report's connection for its latest engagement; every count and amount was computed in
SQL (`fin.forensic.status`).
"""

from pathlib import Path
from typing import Any

import duckdb

from fin.config import Display
from fin.db.rows import fetch_dicts
from fin.fdd.finding_flags import AREA, flag_text
from fin.forensic.status import flag_rows, state_text, status_rows
from fin.output import escape
from fin.report.dd_tables import _label, _m
from fin.report.tables import table

TOP = 8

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
    flags: dict[str, list[dict[str, Any]]] = {}
    for flag in flag_rows(con, root, company, engagement):
        if flag["over_threshold"]:
            flags.setdefault(flag["test"], []).append(flag)
    return {
        "company": company,
        "ran": any(r["outcome"] is not None for r in rows),
        "tests": [{**r, "text": state_text(r)} for r in rows],
        "flags": {
            test: {"shown": f[:TOP], "more": max(len(f) - TOP, 0)} for test, f in flags.items()
        },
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
        "Each test per period, as `fin forensic status` gives it. A flag is an entry for the "
        "company to explain, never a conclusion; a stale run's data or settings changed since it "
        "ran.",
        _status_table(forensic, data["stub"]),
    ]
    titles = {r["test"]: r["title"] for r in forensic["tests"]}
    for test, flags in forensic["flags"].items():
        parts.append(f"**{titles.get(test, test)}** (`{test}`): flags at or above the threshold")
        parts.append(_flag_table(flags["shown"], data["stub"], unit))
        if flags["more"]:
            parts.append(
                f"And {flags['more']} more at or above the threshold, all in `fin forensic flags "
                f"{forensic['company']} --test {test} --over-threshold`."
            )
    parts += ["**Queries raised on flags**", _queries_table(forensic, unit)]
    parts += ["**Forensic findings**", _findings_table(forensic, data["drafts"], unit)]
    return "\n\n".join(parts)


def headline(forensic: dict[str, Any]) -> str:
    """One line for the top of the document: which tests have flags at or above the threshold."""
    titles = {r["test"]: r["title"] for r in forensic["tests"]}
    counts = [
        f"{titles.get(test, test)}: {len(flags['shown']) + flags['more']}"
        for test, flags in forensic["flags"].items()
    ]
    if counts:
        return (
            "**Forensic flags at or above the threshold** (entries for the company to explain, "
            f"under Forensic tests): {'; '.join(counts)}."
        )
    return "" if forensic["ran"] else "No forensic test has run (`fin forensic run`)."


def _status_table(forensic: dict[str, Any], stub: str | None) -> str:
    """One row per test, one column per period; tests with the same state in every period, none
    of it flagged, share a line."""
    periods = list(dict.fromkeys(r["period"] for r in forensic["tests"]))
    states: dict[str, dict[str, str]] = {}
    flagged: set[str] = set()
    for r in forensic["tests"]:
        name = f"{r['title']} ({r['test']})"
        states.setdefault(name, {})[r["period"]] = r["text"]
        if r.get("flagged") or r["state"] == "stale":
            flagged.add(name)
    alike: dict[str, list[str]] = {}
    for name, by_period in states.items():
        if name not in flagged:
            said: dict[str, list[str]] = {}
            for period in periods:
                said.setdefault(by_period.get(period, ""), []).append(_label(period, stub))
            alike.setdefault("; ".join(f"{', '.join(p)}: {t}" for t, p in said.items()), []).append(
                name
            )
    rows = [
        [name, *(by_period.get(p, "") for p in periods)]
        for name, by_period in states.items()
        if name in flagged
    ]
    parts = [
        table(["Test", *(_label(p, stub) for p in periods)], rows, "No test flagged an entry."),
        *(
            f"- {escape.markdown_text(state)}\n  - {'; '.join(map(escape.markdown_text, names))}"
            for state, names in alike.items()
        ),
    ]
    return "\n\n".join(parts)


def _flag_table(flags: list[dict[str, Any]], stub: str | None, unit: Display) -> str:
    rows = [
        [
            f"#{f['flag_id']}",
            _label(f["period"], stub) + (" (stale run)" if f["stale"] else ""),
            f["voucher_no"] or "",
            f["ledger"] or f["account"] or "",
            f["party"] or "",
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

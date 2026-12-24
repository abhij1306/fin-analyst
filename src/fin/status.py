"""`fin status`: one view per company of what is loaded and what is waiting for the user.

For each company (every company database and every inbox/ company folder, or the one named):
- periods in current figures (years, halves, quarters, nine months) and the gaps between them (a
  year, half or quarter missing between the first and last loaded);
- held documents (fin.findings) with their open findings;
- findings open and accepted;
- mapping items waiting for review (review/<company>/pending.json);
- checks that did not run on loaded and held documents, and what would make them run
  (fin.validate.not_run);
- figures in loaded and held documents read by Claude (a reading file) or by the PDF add-on,
  as information: whether they are trusted is the user's decision (`fin verify` checks them);
- figures the user stated where no document gives them, and figures corrected with `fin fact
  correct` (fin.facts), as information;
- files in the company's folders not loaded yet, by size and time, those fin cannot load, with the
  reason, and those stored only as plain tables (`fin.intake.store.not_loaded`);
- with an open diligence engagement: its queries by status, proposed adjustments, and each gate's
  state (fin.diligence.gates);
- how many items of each kind wait for the user (WAITING): the owner of the counts `fin status`
  and the deal page show.

What the status reads from the company database, the gate states included, is worked out once per
state of that database, of the mapping items waiting for review and of what a gate reads outside it
(`fin.db.conn.remembered`, `fin.diligence.gates.outside`): every page's tab counts read it.
"""

import re
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb

from fin.audit.errors import PlaybookUnreadable
from fin.audit.logger import Run
from fin.checks import proposed_count as proposed_checks
from fin.db.conn import connect, remembered
from fin.db.rows import fetch_dicts
from fin.db.schema import ensure_database
from fin.diligence import (
    customer_groups,
    customer_merges,
    customers,
    ledgers,
    product_classes,
    stock_groups,
)
from fin.diligence.engagement import QUERY_STATUSES, open_engagement_row
from fin.diligence.gates import Context, digest, off_note, outside, states
from fin.extract.periods import PERIOD
from fin.extract.profile_store import rows as profile_rows
from fin.extract.profiles import DATA_FOLDER
from fin.fdd import tax_ledgers
from fin.figures.measures import list_measures
from fin.intake.store import Left, not_loaded
from fin.map.review import open_items, read_pending
from fin.metrics.saved import proposed_count as proposed_metrics
from fin.output.listed import few
from fin.paths import COMPANY_NAME, companies_dir, company_db_path
from fin.periods import is_year
from fin.plain.remove import TABLES, format_table
from fin.playbook.resolve import proposed_count
from fin.validate.not_run import format_not_run, list_not_run

KINDS = {12: "years", 6: "halves", 3: "quarters", 9: "nine_months"}
WAITING = {
    "mappings": "mapping items to review",
    "ledgers": "Tally ledgers to review",
    "customers": "customer sectors to review",
    "products": "product classes to review",
    "stock": "stock groups to review",
    "measures": "measures to confirm or reject (shared by every company)",
    "merges": "customer merges to review",
    "groups": "customer groups to review",
    "tax": "tax ledger classes to review",
    "related": "related party links to review",
    "netdebt": "net debt classes to review",
    "matches": "bank matches to review",
    "reference_lines": "proposed reference lines to confirm or reject",
    "open_findings": "open findings on filed data",
    "inbox": "files not loaded yet (`fin ingest <company>`)",
    "queries": "queries to approve, mark sent or close",
    "adjustments": "proposed adjustments to decide",
    "fdd_drafts": "draft FDD findings to mark final or drop",
    "provisions": "provision ledgers to confirm or reject",
    "netdebt_items": "net debt items to accept or reject",
    "playbook": "proposed playbook entries to confirm or reject",
    "profiles": "proposed column profiles to confirm or reject (shared by every company)",
    "metrics": "proposed metrics to confirm or reject",
    "checks": "proposed saved checks to confirm or reject",
}
QUERY_ACTIONABLE = ("draft", "approved", "answered")
WAITING_STATUS = (
    "company", "periods", "open_findings", "pending_mappings", "files_not_loaded", "diligence",
    "waiting", "playbook_problem",
)  # fmt: skip
"""The keys `_status` gives when only what waits is asked for."""
_COMPANY_WAITING = """
SELECT
    (SELECT count(*) FROM netdebt_classes WHERE status = 'proposed'),
    (SELECT count(*) FROM reference_lines WHERE status = 'proposed'),
    (SELECT count(*) FROM findings WHERE status = 'open')
"""
_ENGAGEMENT_WAITING = """
SELECT
    (SELECT count(*) FROM related_party_links WHERE engagement_id = $1 AND status = 'proposed'),
    (SELECT count(*) FROM match_proposals WHERE engagement_id = $1 AND status = 'proposed'),
    (SELECT count(*) FROM fdd_findings WHERE engagement_id = $1 AND status = 'draft'),
    (SELECT count(*) FROM netdebt_items WHERE engagement_id = $1 AND status = 'proposed'),
    (SELECT count(*) FROM provision_ledgers WHERE status = 'proposed')
"""

_SUMMARY = """
SELECT
    (SELECT count(*) FROM findings WHERE status = 'accepted'),
    (SELECT count(*) FROM facts f JOIN documents d USING (doc_id)
     WHERE f.read_by LIKE 'ai:%' AND d.status IN ('loaded', 'held')),
    (SELECT count(*) FROM facts f JOIN documents d USING (doc_id)
     WHERE f.read_by <> 'fin' AND f.read_by NOT LIKE 'ai:%' AND d.status IN ('loaded', 'held')),
    (SELECT count(*) FROM stated_now),
    (SELECT count(*) FROM corrected_now)
"""
_HELD = """
SELECT d.doc_id, d.file_name,
       (SELECT count(*) FROM findings f WHERE f.doc_id = d.doc_id AND f.status = 'open')
FROM documents d WHERE d.status = 'held' ORDER BY d.doc_id
"""


def companies(root: Path) -> list[str]:
    """Every company with a database or an inbox/ folder."""
    names = {path.stem for path in companies_dir(root).glob("*.duckdb")}
    inbox = root / "inbox"
    if inbox.is_dir():
        names |= {p.name for p in inbox.iterdir() if p.is_dir() and COMPANY_NAME.match(p.name)}
    return sorted(names)


def gaps(periods: list[str]) -> list[str]:
    """Years, halves and quarters missing between the first and last of their kind in `periods`. A
    transition year (`FY24T`, `fin.periods`) is outside the twelve-month steps: it fills no gap."""
    by_kind: dict[str, set[int]] = {"": set(), "H": set(), "Q": set()}
    for period in periods:
        part = period[5:]
        if re.fullmatch(PERIOD, period) is None or "T" in period or part == "9M":
            continue
        year, kind = int(period[2:4]), part[:1]
        per_year = {"": 1, "H": 2, "Q": 4}[kind]
        by_kind[kind].add(year * per_year + int(part[1:] or 1) - 1)
    missing = []
    for kind, per_year in (("", 1), ("H", 2), ("Q", 4)):
        found = by_kind[kind]
        for index in range(min(found, default=0), max(found, default=-1) + 1):
            if index not in found:
                year, part = divmod(index, per_year)
                missing.append(f"FY{year:02d}" + (f"-{kind}{part + 1}" if kind else ""))
    return missing


def _waiting_in_database(
    con: duckdb.DuckDBPyConnection, root: Path, company: str, pending: dict[str, Any]
) -> tuple[Any, ...]:
    """What the status bar and the tab counts read from the company database: computed once per
    state of the database, of the mapping items waiting and of `outside` (`remembered`)."""
    periods: dict[str, list[str]] = {kind: [] for kind in KINDS.values()}
    for period, months in con.execute(
        "SELECT DISTINCT period, period_months FROM current_facts "
        "ORDER BY period_months DESC, period"
    ).fetchall():
        periods["years" if is_year(period) else KINDS[months]].append(period)
    diligence = _diligence(con, root, company, open_items(pending))
    counts = _counts(con, diligence)
    return periods, diligence, counts


def _rest_in_database(con: duckdb.DuckDBPyConnection) -> tuple[Any, ...]:
    """The rest of what `company_status` reads from the company database, once per state of it:
    held documents, the findings and figures counted, the checks that did not run, the plain
    tables."""
    held = [
        {"doc_id": doc_id, "file": name, "open_findings": n}
        for doc_id, name, n in con.execute(_HELD).fetchall()
    ]
    row = con.execute(_SUMMARY).fetchone()
    assert row is not None
    return held, row, list_not_run(con), fetch_dicts(con, TABLES)


def company_status(run: Run, company: str) -> dict[str, Any]:
    return _status(run, company, full=True)


def _status(run: Run, company: str, *, full: bool) -> dict[str, Any]:
    db = company_db_path(run.root, company)
    left: Left
    periods: dict[str, list[str]] = {kind: [] for kind in KINDS.values()}
    held: list[dict[str, Any]] = []
    accepted = by_claude = by_addon = stated = corrected = 0
    diligence = None
    not_run: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    pending = read_pending(run.root, company)
    if not db.is_file():
        left = not_loaded(run.root, company, None)
    else:
        ensure_database(db, "company")
        with connect(db) as con:
            left = not_loaded(run.root, company, con)
            key = ("company status", company, digest(open_items(pending)), outside(run.root))
            found = remembered(
                con, key, lambda: _waiting_in_database(con, run.root, company, pending)
            )
            if full:
                held, row, not_run, tables = remembered(
                    con, ("company status rest",), lambda: _rest_in_database(con)
                )
                accepted, by_claude, by_addon, stated, corrected = row
        periods, diligence, counts = found
        if diligence is not None and (note := off_note(run.root)):
            diligence["gates_off"] = note
    playbook, playbook_problem = _playbook(run.root, company)
    counts |= {
        "mappings": len(open_items(pending)),
        "inbox": len(left.waiting),
        "playbook": playbook,
        "profiles": len(profile_rows(run.root, status="proposed", origin=DATA_FOLDER)),
        "metrics": proposed_metrics(run.root, company),
        "measures": len(list_measures(run.root, "proposed")),
        "checks": proposed_checks(run.root, company),
    }
    status = {
        "company": company,
        "periods": periods,
        "gaps": gaps([p for kind in ("years", "halves", "quarters") for p in periods[kind]]),
        "held_documents": held,
        "open_findings": counts.get("open_findings", 0),
        "accepted_findings": accepted,
        "pending_mappings": len(open_items(pending)),
        "checks_not_run": not_run,
        "read_by_claude": by_claude,
        "read_by_pdf_addon": by_addon,
        "stated_figures": stated,
        "corrected_figures": corrected,
        "files_not_loaded": left.waiting,
        "files_unread": left.unread,
        "plain_tables": tables,
        "diligence": diligence,
        "waiting": {key: counts.get(key, 0) for key in WAITING},
        "playbook_problem": playbook_problem,
    }
    return status if full else {key: status[key] for key in WAITING_STATUS}


def _playbook(root: Path, company: str) -> tuple[int, str | None]:
    """Proposed playbook entries for the company (SPEC-22), or why playbook.toml cannot be read:
    the status shows that instead of a count."""
    try:
        return proposed_count(root, company), None
    except PlaybookUnreadable as error:
        return 0, f"{error.code}: {error.message}"


def _counts(con: duckdb.DuckDBPyConnection, diligence: dict[str, Any] | None) -> dict[str, int]:
    """What waits for the user in the company database (WAITING); the review kinds count the
    rows `fin review list --<kind>` lists, but for the sectors and the revenue classes: nothing
    needs one, so only the proposed ones wait. Items of an engagement count only while it is
    open, and so do provision ledgers: they are decided only in an open one."""
    row = con.execute(_COMPANY_WAITING).fetchone()
    assert row is not None

    def proposed(rows: list[dict[str, Any]]) -> int:
        return sum(r["status"] == "proposed" for r in rows)

    counts = {
        "ledgers": len(ledgers.read(con, True)),
        "customers": proposed(customers.read(con, True)),
        "products": proposed(product_classes.read(con, True)),
        "stock": len(stock_groups.read(con, True)),
        "merges": len(customer_merges.read(con, True)),
        "groups": len(customer_groups.read(con, True)),
        "tax": len(tax_ledgers.read(con, True)),
        "netdebt": row[0],
        "reference_lines": row[1],
        "open_findings": row[2],
    }
    if diligence is None:
        return counts
    found = con.execute(_ENGAGEMENT_WAITING, [diligence["engagement_id"]]).fetchone()
    assert found is not None
    return counts | {
        "related": found[0],
        "matches": found[1],
        "fdd_drafts": found[2],
        "netdebt_items": found[3],
        "provisions": found[4],
        "queries": sum(diligence["queries"].get(s, 0) for s in QUERY_ACTIONABLE),
        "adjustments": diligence["proposed_adjustments"],
    }


def _diligence(
    con: duckdb.DuckDBPyConnection, root: Path, company: str, pending: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """The open engagement in short (None when there is none): queries by status (those with any),
    proposed adjustments, and each gate's state."""
    engagement = open_engagement_row(con)
    if engagement is None:
        return None
    engagement_id = engagement["engagement_id"]
    by_status = dict(
        con.execute(
            "SELECT status, count(*) FROM accountant_queries WHERE engagement_id = ? "
            "GROUP BY status",
            [engagement_id],
        ).fetchall()
    )
    proposed = con.execute(
        "SELECT count(*) FROM adjustments WHERE engagement_id = ? AND status = 'proposed'",
        [engagement_id],
    ).fetchone()
    assert proposed is not None
    return {
        "engagement_id": engagement_id,
        "periods": engagement["periods"],
        "queries": {s: by_status[s] for s in QUERY_STATUSES if by_status.get(s)},
        "proposed_adjustments": proposed[0],
        "gates": states(Context(con, company, engagement, pending, root=root)),
    }


def status(run: Run, company: str | None) -> list[dict[str, Any]]:
    names = [company] if company is not None else companies(run.root)
    result = [company_status(run, name) for name in names]
    run.event("status", f"status of {len(result)} companies")
    return result


def _list(items: list[str]) -> str:
    return ", ".join(items) if items else "none"


def brief_checks(rows: list[dict[str, Any]]) -> dict[str, int]:
    """How many documents each check did not run on, by check."""
    return Counter(row["check_name"] for row in rows)


def _not_run(s: dict[str, Any], full: bool) -> str:
    rows = s["checks_not_run"]
    if full or not rows:
        return "".join([f"{len(rows) or 'none'}", *(f"\n    {format_not_run(r)}" for r in rows)])
    return ", ".join(f"{name} {n}" for name, n in brief_checks(rows).items())


def _tables(s: dict[str, Any], full: bool) -> str:
    rows = s["plain_tables"]
    if full or not rows:
        return "".join([f"{len(rows) or 'none'}", *(f"\n    {format_table(t)}" for t in rows)])
    files = len({t["file_id"] for t in rows})
    return f"{len(rows)} from {files} files (table_sheets names them, or `--full`)"


def _unread(files: dict[str, str], full: bool) -> str:
    """The files fin cannot load, by reason."""
    by: dict[str, list[str]] = {}
    for name, why in files.items():
        by.setdefault(why, []).append(name)
    said = [f"{few(names, len(names) if full else 3)}: {why}" for why, names in by.items()]
    return "; ".join(said)


def format_status(result: list[dict[str, Any]], full: bool = True) -> str:
    """Each company's state as text; without `full` only the lines that say something, and lists as
    counts."""
    if not result:
        return "no companies yet: run `fin ingest <company> <the company's folder>`"
    out = []
    for s in result:
        c, p = s["company"], s["periods"]
        held = [
            f"doc_id {d['doc_id']} {d['file']} ({d['open_findings']} open)"
            for d in s["held_documents"]
        ]
        waiting = s["files_not_loaded"]
        lines = {
            "years": _list(p["years"]),
            "halves": _list(p["halves"]),
            "quarters": _list(p["quarters"]),
            "nine months": _list(p["nine_months"]),
            "gaps": _list(s["gaps"]),
            "held documents": _list(held),
            "findings": f"{s['open_findings']} open, {s['accepted_findings']} accepted",
            "mappings waiting for review": s["pending_mappings"] or "none",
            "checks not run": _not_run(s, full),
            "figures read by Claude": s["read_by_claude"] or "none",
            "figures read by the PDF add-on": s["read_by_pdf_addon"] or "none",
            "figures stated by the user": s["stated_figures"] or "none",
            "figures corrected (`fin fact list`)": s["corrected_figures"] or "none",
            "files not loaded": few(waiting, len(waiting) if full else 8) or "none",
            "files fin cannot load": _unread(s["files_unread"], full) or "none",
            "plain tables (`fin sql`)": _tables(s, full),
        }
        always = ("years", "held documents", "findings", "files not loaded")
        out += [
            c,
            *(
                f"  {name}: {said}"
                for name, said in lines.items()
                if full or said != "none" or name in always
            ),
            f"  waiting for you: {waiting_line(s['waiting'])}",
            *([f"  playbook: {s['playbook_problem']}"] if s["playbook_problem"] else []),
        ]
        out += _format_diligence(s["diligence"])
    return "\n".join(out)


def waiting_for_user(run: Run, company: str) -> str:
    """What waits for the user, in one line."""
    return waiting_line(_status(run, company, full=False)["waiting"])


def waiting_line(counts: dict[str, int]) -> str:
    return "; ".join(f"{n} {WAITING[key]}" for key, n in counts.items() if n) or "nothing"


def _format_diligence(d: dict[str, Any] | None) -> list[str]:
    if d is None:
        return []
    queries = ", ".join(f"{status} {n}" for status, n in d["queries"].items()) or "none"
    gates = ", ".join(f"{name} {state}" for name, state in d["gates"].items())
    return [
        f"  engagement #{d['engagement_id']} ({d['periods']}): queries {queries}; "
        f"proposed adjustments {d['proposed_adjustments']}",
        f"  gates: {gates}",
        *([f"  {d['gates_off']}"] if d.get("gates_off") else []),
    ]

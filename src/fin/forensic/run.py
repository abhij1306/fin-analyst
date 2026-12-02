"""`fin forensic run`: run the tests for the open engagement's periods and keep every run.

Each (test, period) gets a forensic_runs row and its flags. Earlier runs and their flags stay (a
query keeps the flags it was raised on); the latest is current. A test reports "cannot run" when a
file it reads is not loaded for the period or an input it needs is not set, and "too few entries"
below its minimum population. The input hash is the test's settings, the query threshold, the
loaded Ledger Vouchers, trial balances and registers and the confirmed mappings (a bank test's: the
loaded bank statements and the register parties): when any changes, the run is stale. Each run logs,
per test, the thresholds used, the population, the flagged count and the count just outside a
threshold, with no ledger or party name (owner, 2026-11-28: "tune later but keep logs").
"""

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from fin import wording
from fin.audit.errors import ForensicTestUnknown, SavedCheckFailed
from fin.audit.logger import Run
from fin.db.conn import transaction
from fin.diligence.engagement import company_database, require_open
from fin.diligence.mask import Parties
from fin.forensic import checks as saved_checks
from fin.forensic.books import Books, Context, load
from fin.forensic.registry import Flag, ForensicTest, Outcome, tests
from fin.playbook.rule_kinds import show
from fin.playbook.rules_forensic import FORENSIC
from fin.playbook.values import read as read_rule
from fin.reconcile import periods_of

KIND_NAMES = {
    "ledger_vouchers": "Ledger Vouchers",
    "trial_balance": "trial balance",
    "bank": "bank statement",
}
UNCONFIRMED = "; the ledger's mapping is not confirmed"


def forensic_values(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Each forensic rule's value for the company database's engagement in force (None: an input
    the user has not stated)."""
    return {name: read_rule(con, name).value for name in FORENSIC}


def used_settings(
    test: ForensicTest, values: dict[str, Any], engagement: dict[str, Any]
) -> dict[str, str]:
    """The settings and engagement terms a run of the test used, as shown."""
    used = {key: show(values[key]) for key in test.settings}
    return used | {term: str(engagement[term]) for term in test.terms}


def test_hash(
    test: ForensicTest, values: dict[str, Any], engagement: dict[str, Any], data_hash: str
) -> str:
    """What a run of the test depends on, as one sha256."""
    used = used_settings(test, values, engagement)
    threshold = Decimal(engagement["query_threshold"])
    text = json.dumps([test.name, used, str(threshold), data_hash], sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def choose(
    engagement: dict[str, Any],
    test: str | None,
    period: str | None,
    known: dict[str, ForensicTest] | None = None,
) -> tuple[list, list]:
    """(tests, periods) to run, of `known` (default the registered tests). E991 for an unknown test
    or a period not in the engagement."""
    known, periods = known if known is not None else tests(), periods_of(engagement)
    if test is not None and test not in known:
        raise ForensicTestUnknown(
            f"no forensic test {test!r}; the tests are {', '.join(known)}"
        ).with_context(test=test)
    if period is not None and period not in periods:
        raise ForensicTestUnknown(
            f"{period} is not a period of the open engagement ({', '.join(periods)}); nothing run"
        ).with_context(period=period)
    chosen = [known[test]] if test else list(known.values())
    return chosen, [period] if period else periods


def _outcome(test: ForensicTest, ctx: Context, books: Books) -> Outcome:
    if test.family == saved_checks.FAMILY:
        return test.run(ctx)
    missing = [k for k in test.kinds if k not in books.loaded.get(ctx.period, set())]
    if missing:
        names = " and ".join(KIND_NAMES.get(k, k) for k in missing)
        return Outcome.cannot(f"a loaded {names} for {ctx.period}")
    unset = [key for key in test.settings if ctx.settings[key] is None]
    if unset:
        return Outcome.cannot(f"the playbook rule {', '.join(unset)} (`fin playbook add --rule`)")
    outcome = test.run(ctx)
    left_out = books.bank.left_out(ctx.period) if books.bank and "bank" in test.kinds else None
    notes = [left_out]
    if outcome.outcome == "ran":
        notes += [
            _unclassified(ctx),
            *(_no_type(ctx, key) for key in TYPE_KEYS if key in test.settings),
        ]
    outcome.needs = "; ".join(filter(None, [outcome.needs, *notes])) or None
    return outcome


TYPE_KEYS = ("journal_types", "credit_note_types")


def _unclassified(ctx: Context) -> str | None:
    """The ledgers of the period a test looked up and found no confirmed mapping for."""
    ledgers = {x.ledger for x in ctx.lines if x.ledger in ctx.unmapped}
    if not ledgers:
        return None
    lines = sum(x.ledger in ledgers for x in ctx.lines)
    return (
        f"a confirmed mapping for {len(ledgers)} ledger(s) on {lines} line(s) of {ctx.period}: "
        "the test could not classify them"
    )


def _no_type(ctx: Context, key: str) -> str | None:
    """Says so when no voucher in the lines the setting is read on (the period's; the next
    period's for credit notes) is of a type it names."""
    period = ctx.period if key == "journal_types" else ctx.books.next(ctx.period)
    lines = ctx.books.lines.get(period, []) if period else []
    if not lines or any(ctx.of_types(x, key) for x in lines):
        return None
    found = sorted({(x.voucher_type or "").strip() for x in lines} - {""})
    return (
        f"a voucher of a {key} type ({show(ctx.settings[key])}) in {period}: "
        f"none matched; its types are {', '.join(found) or 'none'}"
    )


def flag_key(test: str, period: str, flag: Flag) -> str:
    """A flag's identity across runs: the test, the period and what it flags (its key, else its
    row, voucher and ledger), never its wording."""
    thing = list(flag.key) if flag.key else [flag.source, flag.voucher_no, flag.ledger]
    return json.dumps([test, period, *thing], default=str)


CARRY = """
SELECT DISTINCT l.finding_id, n.flag_id, o.flag_id AS old_id
FROM fdd_finding_flags l
JOIN forensic_flags o ON o.flag_id = l.flag_id
JOIN forensic_runs r ON r.forensic_run_id = o.forensic_run_id
JOIN forensic_flags n ON n.forensic_run_id = ? AND n.flag_key = o.flag_key
WHERE r.engagement_id = ? AND o.forensic_run_id <> n.forensic_run_id
"""


def carry_findings(
    con: duckdb.DuckDBPyConnection, forensic_run_id: int, engagement_id: int
) -> None:
    """An FDD finding resting on a flag of an earlier run now rests on the same flag of this run
    (same identity); a link whose flag this run no longer gives stays, and the finding says so."""
    for finding_id, new_id, old_id in con.execute(
        CARRY, [forensic_run_id, engagement_id]
    ).fetchall():
        con.execute(
            "DELETE FROM fdd_finding_flags WHERE finding_id = ? AND flag_id IN (?, ?)",
            [finding_id, old_id, new_id],
        )
        con.execute(
            "INSERT INTO fdd_finding_flags (finding_id, flag_id) VALUES (?, ?)",
            [finding_id, new_id],
        )


def _store(
    con: duckdb.DuckDBPyConnection,
    run: Run,
    context: tuple[dict[str, Any], Books, Parties],
    test: ForensicTest,
    ctx: Context,
    outcome: Outcome,
    digest: str,
) -> dict[str, Any]:
    engagement, books, parties = context
    used = used_settings(test, ctx.settings, engagement)
    used["query_threshold"] = str(ctx.threshold)
    over = [f.amount is None or abs(f.amount) >= ctx.threshold for f in outcome.flags]
    row = con.execute(
        "INSERT INTO forensic_runs (engagement_id, test, period, outcome, population, minimum, "
        "needs, not_whole, settings, flagged, over_threshold, near_misses, input_hash, run_id, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "RETURNING forensic_run_id",
        [
            engagement["engagement_id"],
            test.name,
            ctx.period,
            outcome.outcome,
            outcome.population,
            outcome.minimum,
            outcome.needs,
            outcome.not_whole,
            json.dumps(used, sort_keys=True),
            len(outcome.flags),
            sum(over),
            outcome.near_misses,
            digest,
            run.run_id,
            datetime.now(UTC).replace(tzinfo=None),
        ],
    ).fetchone()
    if row is None:  # pragma: no cover
        raise RuntimeError("no forensic run id returned")
    for flag, is_over in zip(outcome.flags, over, strict=True):
        account = flag.account or books.accounts.get(flag.ledger or "")
        confirmed = account is not None if flag.ledger and not flag.account else None
        reason = flag.reason + (UNCONFIRMED if confirmed is False else "")
        con.execute(
            'INSERT INTO forensic_flags (forensic_run_id, test, period, file_id, sheet, "row", '
            "page, source, voucher_type, voucher_no, entry_date, ledger, account, "
            "mapping_confirmed, party, amount, reason, over_threshold, flag_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                row[0],
                test.name,
                ctx.period,
                flag.file_id,
                flag.sheet,
                flag.row,
                flag.page,
                flag.source,
                flag.voucher_type,
                flag.voucher_no,
                flag.entry_date,
                flag.ledger,
                account or flag.ledger,
                confirmed,
                flag.party or parties.token(flag.ledger),
                flag.amount,
                reason,
                is_over,
                flag_key(test.name, ctx.period, flag),
            ],
        )
    carry_findings(con, row[0], engagement["engagement_id"])
    return {
        "forensic_run_id": row[0],
        "test": test.name,
        "period": ctx.period,
        "outcome": outcome.outcome,
        "population": outcome.population,
        "minimum": outcome.minimum,
        "needs": outcome.needs,
        "not_whole": outcome.not_whole,
        "flagged": len(outcome.flags),
        "over_threshold": sum(over),
        "near_misses": outcome.near_misses,
        "settings": used,
    }


def run_tests(
    run: Run, root: Path, company: str, test: str | None = None, period: str | None = None
) -> list[dict[str, Any]]:
    """Run the tests (default all) for the periods (default the engagement's); each test and period
    is stored in its own transaction, so one that fails keeps the runs stored before it.
    E803 without an open engagement, E991 for an unknown test or period; E721 after the rest are
    stored when a confirmed saved check failed to run (it stores nothing)."""
    results = []
    with company_database(run, company, write=True) as con:
        engagement = require_open(con, company)
        values = forensic_values(con)
        books = load(con, engagement)
        threshold = Decimal(engagement["query_threshold"])
        checks = saved_checks.ran(con, root, threshold)
        known = {**tests(), **{name: c.test for name, c in checks.items()}}
        chosen, periods = choose(engagement, test, period, known)
        context = (engagement, books, Parties(con))
        failed = [checks[t.name] for t in chosen if t.name in checks and checks[t.name].error]
        for t in chosen:
            if t.name in checks and checks[t.name].error:
                continue
            digest = (
                checks[t.name].digest
                if t.name in checks
                else test_hash(t, values, engagement, books.hash_for(t))
            )
            for p in periods:
                ctx = Context(books, p, values, threshold, int(engagement["invoice_due_days"]))
                outcome = _outcome(t, ctx, books)
                with transaction(con):
                    result = _store(con, run, context, t, ctx, outcome, digest)
                results.append(result)
                run.event("forensic", log_line(result), context={"company": company, **result})
    if failed:
        said = "; ".join(f"saved check {c.test.name} failed to run: {c.error}" for c in failed)
        raise SavedCheckFailed(
            wording.check_failed(
                f"{said}. The other tests ran and are stored ({len(results)} runs)", company
            )
        )
    return results


def log_line(result: dict[str, Any]) -> str:
    """'je_round FY25: ran, 3 flagged (3 at or above the threshold) of 512; 1 just outside'."""
    head = f"{result['test']} {result['period']}: "
    if result["outcome"] == "cannot_run":
        return head + f"cannot run: needs {result['needs']}"
    if result["outcome"] == "too_few":
        return head + f"too few entries: {result['population']} of {result['minimum']} needed"
    of = f" of {result['population']}" if result["population"] is not None else ""
    text = head + (
        f"ran, {result['flagged']} flagged ({result['over_threshold']} at or above the "
        f"threshold){of}; {result['near_misses']} just outside"
    )
    return text + (f"; cannot run for {result['needs']}" if result["needs"] else "")

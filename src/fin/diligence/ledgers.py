"""Tally ledgers mapped to Schedule III accounts (`fin map ledgers`; `fin review ... --ledgers`).

A trial balance load adds its new ledgers to `ledger_accounts` (db/schema/sources.sql) as
pending (`sync`). Claude proposes an account for each (`propose`, like `fin map propose`);
nothing is applied. The user confirms (`confirm`) or rejects (`reject`) them in review
(`fin.diligence.mapping_table`, scope 'ledger', section the ledger's group); fin never confirms one
on its own. Only confirmed ledgers roll up into accounts (`fin.reconcile.tb_vs_statements`, the
`stub_figures` view); the others are flagged as unmapped, never guessed.

An account must be a balance sheet or profit and loss account in rupees. Its side says how its
balance reads from the trial balance: 1 for a debit-natured account (assets, expenses), -1 for a
credit-natured one (equity, liabilities, income), from the dictionary tree (`side`).
"""

from typing import Any

import duckdb

from fin.audit.errors import InvalidMapping
from fin.audit.logger import Run
from fin.db.conn import utcnow
from fin.db.rows import remembered_dicts
from fin.diligence import mapping_table
from fin.diligence.engagement import company_database
from fin.map.dictionary import Account, load_accounts
from fin.wording import ledger_rejected, ledger_without_account, unknown_account, unknown_ledgers

STATEMENTS = ("balance_sheet", "profit_and_loss")
DEBIT_ROOTS = ("total_assets", "total_financial_assets", "total_non_financial_assets")
OPEN = ("pending", "proposed")
NAMED = 20
EXAMPLES = 4


def lineage(accounts: dict[str, Account], name: str) -> list[str]:
    """The account and the subtotals it adds into, nearest first."""
    out = [name]
    while (parent := accounts[out[-1]].parent) is not None and parent not in out:
        out.append(parent)
    return out


def side(accounts: dict[str, Account], name: str) -> int:
    """1 when the account's balance is a debit (assets, expenses), -1 when it is a credit."""
    chain = lineage(accounts, name)
    sign = 1
    for account in chain[:-1]:
        sign *= accounts[account].sign or 1
    return sign * (1 if chain[-1] in DEBIT_ROOTS else -1)


def check_account(accounts: dict[str, Account], account: Any, what: str) -> Account:
    """The dictionary account a ledger may map to. E304 otherwise."""
    if not isinstance(account, str) or account not in accounts:
        raise InvalidMapping(unknown_account(what, account))
    found = accounts[account]
    if found.statement not in STATEMENTS or found.unit != "rupees":
        raise InvalidMapping(
            f"{what}: {account} is a {found.statement} account in {found.unit}; a ledger maps to "
            "a balance sheet or profit and loss account in rupees"
        )
    return found


def sync(con: duckdb.DuckDBPyConnection, run_id: str) -> int:
    """Add the ledgers of the loaded trial balances that are not in `ledger_accounts` yet, as
    pending, in the order they first appear. Returns how many were added."""
    added = con.execute(
        "INSERT INTO ledger_accounts (ledger, group_name, parent_group, status, run_id, "
        "changed_at) SELECT t.ledger, arg_max(t.group_name, t.file_id), "
        "arg_max(t.parent_group, t.file_id), "
        "'pending', ?, ? FROM trial_balance t JOIN source_files s ON s.file_id = t.file_id "
        "WHERE s.status = 'loaded' AND s.kind = 'trial_balance' AND t.row_type = 'ledger' "
        "AND t.ledger NOT IN (SELECT ledger FROM ledger_accounts) "
        'GROUP BY t.ledger ORDER BY min(t.file_id), min(t."row") RETURNING ledger_id',
        [run_id, utcnow()],
    ).fetchall()
    return len(added)


def read(con: duckdb.DuckDBPyConnection, open_only: bool = False) -> list[dict[str, Any]]:
    """The ledgers (only those waiting for a decision when `open_only`), by id, with whether a
    loaded trial balance (in_tb) and loaded Ledger Vouchers (in_lv) have them, and the `balance`
    (debit less credit) of the latest trial balance that has it."""
    where = "WHERE m.status IN ('pending', 'proposed')" if open_only else ""
    return remembered_dicts(
        con,
        "SELECT m.*, EXISTS (SELECT 1 FROM trial_balance t JOIN source_files s USING (file_id) "
        "WHERE s.status = 'loaded' AND t.ledger = m.ledger AND t.row_type = 'ledger') AS in_tb, "
        "EXISTS (SELECT 1 FROM ledger_blocks e JOIN source_files s USING (file_id) "
        "WHERE s.status = 'loaded' AND e.ledger = m.ledger) AS in_lv, b.balance "
        "FROM ledger_accounts m LEFT JOIN (SELECT ledger, arg_max(balance, period) AS balance FROM "
        "(SELECT ledger, period, sum(closing_debit - closing_credit) AS balance "
        "FROM trial_balance_current GROUP BY ALL) GROUP BY ledger) b USING (ledger) "
        f"{where} ORDER BY m.ledger_id",
    )


def list_ledgers(run: Run, company: str, open_only: bool = False) -> list[dict[str, Any]]:
    with company_database(run, company) as con:
        return read(con, open_only)


SPEC = mapping_table.Spec(
    table="ledger_accounts",
    id_col="ledger_id",
    label_col="ledger",
    value_col="account",
    fields=("ledger", "account"),
    noun="ledger",
    section=None,
    scope="ledger",
    error=InvalidMapping,
    source="a ledger of a loaded trial balance (`fin map ledgers <company>`)",
    change="--ledgers --account <account>",
    unknown=unknown_ledgers,
    no_value=ledger_without_account,
    rejected=ledger_rejected,
    closed=True,
    propose_clears=("statement", "side"),
    reject_clears=("statement", "side"),
)


def _checker(accounts: dict[str, Account]) -> mapping_table.Check:
    def check(account: Any, what: str) -> str:
        check_account(accounts, account, what)
        return account

    return check


def _by_ledger(run: Run, company: str, proposals: list[Any]) -> list[Any]:
    """The proposals with each one for a Tally group ({group, account, ...}) as one per ledger of
    that group that is neither confirmed nor proposed by name. E304 for a group with none."""
    groups = [p for p in proposals if isinstance(p, dict) and "group" in p]
    if not groups:
        return proposals
    waiting = [r for r in list_ledgers(run, company) if r["status"] != "confirmed"]
    out = [p for p in proposals if not (isinstance(p, dict) and "group" in p)]
    named = {p.get("ledger") for p in out if isinstance(p, dict)}
    for proposal in groups:
        found = [r["ledger"] for r in waiting if r["group_name"] == proposal["group"]]
        if not found:
            raise InvalidMapping(
                f"no ledger of the group {str(proposal['group'])[:60]!r} waits for an account "
                f"(`fin map ledgers {company}` lists them with their group)"
            )
        rest = {k: v for k, v in proposal.items() if k != "group"}
        out += [{"ledger": ledger, **rest} for ledger in found if ledger not in named]
    return out


def propose(run: Run, company: str, proposals: list[Any]) -> int:
    """Store Claude's proposals ({ledger or group, account, confidence, reason}) on the ledgers;
    nothing is confirmed. All or nothing: a bad proposal (E304) stores none. Returns how many
    ledgers have one stored."""
    accounts = load_accounts(run.root)
    proposals = _by_ledger(run, company, proposals)
    return mapping_table.propose(
        run, company, SPEC, proposals, _checker(accounts),
        noted=lambda account: {"statement": accounts[account].statement},
    )  # fmt: skip


def confirm(
    run: Run, company: str, ids: list[int], account: str | None = None, *, actor: str
) -> list[dict[str, Any]]:
    """Confirm the ledgers' proposed accounts (or `account` instead), all or nothing. E304 for an
    unknown id, a rejected ledger (it waits for a new proposal), a ledger with no proposal and no
    `account`, or an account a ledger cannot map to. E803 when the latest engagement is closed."""
    accounts = load_accounts(run.root)
    return mapping_table.confirm(
        run, company, SPEC, ids, account, actor=actor, check=_checker(accounts),
        extra=lambda chosen: {
            "statement": accounts[chosen].statement, "side": side(accounts, chosen)
        },
    )  # fmt: skip


def reject(run: Run, company: str, ids: list[int], *, actor: str) -> list[dict[str, Any]]:
    """Reject the ledgers' proposals, all or nothing (E304 for an unknown id). A rejected ledger
    is unmapped until a new proposal is confirmed."""
    return mapping_table.reject(run, company, SPEC, ids, actor=actor)


def found_in(row: dict[str, Any]) -> str:
    """The loaded files that have the ledger: trial balance, vouchers, both or neither ("")."""
    places = (("trial balance", row["in_tb"]), ("vouchers", row["in_lv"]))
    return ", ".join(name for name, present in places if present)


def balance_text(row: dict[str, Any]) -> str:
    """The latest balance in rupees with its side, e.g. `4,512,000.00 Cr`."""
    if row["balance"] is None:
        return ""
    side = " Cr" if row["balance"] < 0 else " Dr" if row["balance"] else ""
    return f"{abs(row['balance']):,.2f}{side}"


def by_group(rows: list[dict[str, Any]], full: bool) -> list[str]:
    """The ledgers with no proposal yet, a line per Tally group, the largest first: every name of a
    group of `NAMED` or fewer, `EXAMPLES` of a longer one (parties, mostly) unless `full`;
    then how many proposals wait for the user."""
    groups: dict[str, list[str]] = {}
    for r in rows:
        if r["account"] is None:
            groups.setdefault(r["group_name"] or "no group", []).append(r["ledger"])
    out = []
    for group, names in sorted(groups.items(), key=lambda g: -len(g[1])):
        shown = names if full or len(names) <= NAMED else names[:EXAMPLES]
        rest = f"; and {len(names) - len(shown)} more (`--full`)" if len(shown) < len(names) else ""
        out.append(f"{group} ({len(names)}): {'; '.join(shown)}{rest}")
    proposed = sum(1 for r in rows if r["account"] is not None)
    if proposed:
        out.append(f"{proposed} proposed, waiting for the user (`fin review list --ledgers`)")
    return out or ["no ledgers waiting"]


def format_ledger(row: dict[str, Any]) -> str:
    where = found_in(row)
    line = f"ledger #{row['ledger_id']} [{row['status']}] {row['ledger']!r}"
    line += f" in {row['group_name'] or '-'} ({where or 'in no loaded file'})"
    if row["account"]:
        line += f" -> {row['account']}"
        if row["status"] != "confirmed" and row["confidence"] is not None:
            line += f" (confidence {row['confidence']}): {row['reason']}"
    return line

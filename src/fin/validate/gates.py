"""Validation gates (docs/product.md). `fin.ingest` runs `validate_document` on every staged
document, inside its transaction, before COMMIT.

Checks, for each period and scope in the document (tolerances: the playbook rules
`tolerance_<check>`). A period is a fiscal year, quarter, half year or nine months ("FY25",
"FY26-Q1", "FY26-H1"), so only like periods are ever compared. An account a document prints on
several lines counts once, as their sum (`document_facts` in the company database).

- balance_sheet (E401): total assets = total equity and liabilities (a half-year balance sheet
  too).
- subtotal (E402): every balance-sheet, P&L and cash flow subtotal the document reports = the sum of
  its lines, following `dictionary.accounts` (parent, sign). A subtotal the document does not
  show is replaced by the sum of its own lines. The tolerance is at least half a printed unit
  for the subtotal and each line (a statement in whole Rs million rounds each by up to half a
  million). A total expenditure printed above finance cost or depreciation, and tying without
  them, is checked without them.
- cash_flow (E403): the cash flow's closing cash (account closing_cash) = balance-sheet cash
  (account cash). Runs only when the document has both, so a results statement without a cash flow
  skips it, and so does an old-format balance sheet that prints one "cash and bank balances" line
  (cash_and_bank_balances, which also holds other bank balances). When closing cash nets off bank
  overdrafts (Ind AS 7) and the cash flow prints them (account cf_overdraft_in_cash, e.g. "Cash and
  cash equivalents as above / Bank overdraft"), the check is closing cash = balance-sheet cash less
  the overdrafts, whether the line is printed negative or positive. Any other difference is a
  finding; no other line of the statement can match it away.
- pbt_tie (E410): the cash flow's profit before tax (account cf_pbt) = the P&L's (account pbt),
  so a unit slip on one sheet does not load clean. Runs when the document has both; when it has
  the cash flow's line but no confirmed P&L profit before tax, it does not run and says so. A
  document with no cash flow (a results statement) has nothing to tie.
- cross_document (E404): every figure equals the same company / period / scope / account in
  each other loaded document (for example a comparative column vs that year's own document, or a
  half-year filing's Q1 column vs the Q1 filing). A difference is recorded once: a comparison
  the other document already holds as an open or accepted finding is not made again from this
  side, so checking a document again never moves an accepted difference onto it.
- unit_sanity (E405): a figure that differs from another document by exactly a unit factor (the
  ratio of two units fin reads, such as 100 for crores vs lakhs, or 1000 for lakhs vs thousand
  rupees) is a unit mistake, reported as E405 instead of E404. A single document with a wrong unit
  and no overlap with another document cannot be caught this way.

Only facts with a confirmed account take part. A check whose inputs are missing (no total line, or
unmapped lines in the statement) does not run and says so in a warning event and in
`checks_not_run`, with what would make it run (`fin.validate.not_run`). Unmapped lines that
cannot be part of a subtotal do not stop the subtotal check: a nil line, a per-share line (EPS,
face value), and on the P&L the split of profit between owners and non-controlling interests and
memo lines (EBITDA, gross profit, a margin or growth percentage, the number of employees).

Sign of exceptional and extraordinary items: they are stored as printed. Schedule III prints a
charge as positive and subtracts it ("V - VI"), but some companies print a gain as positive and add
it ("iii + iv"). The subtotal check tries the dictionary sign (-1) first, then +1, and the message
says when the document adds them.

What fin did not read as filed (an unread page, sheet or cell, figures with no unit stated or in
another currency) is a finding too (`fin.validate.not_read`).

Every check that runs is appended to the audit table `validation_results`, pass or fail.
`validate_document` returns each failed check as a finding (`fin.findings`): what the company filed
does not add up, which is for the user to see and decide, not a failure. The finding has this
document's figure (fin_*) and what it was compared with (other_*), each with its page or cell, and
names the mappings behind it that were made in review (`fin.validate.finding_rows`).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

import duckdb

from fin.audit.errors import UnexpectedError
from fin.extract.units import RUPEES_PER_UNIT
from fin.map.dictionary import Account, load_accounts
from fin.map.normalize import normalize_label
from fin.playbook.values import read as read_rule
from fin.validate.finding_rows import CODES, finding, reviewed_mappings
from fin.validate.not_read import not_read_findings
from fin.validate.not_run import (
    CROSS_DOCUMENT,
    NO_OTHER_DOCUMENT,
    OTHER_DOCUMENT,
    NotRun,
    needs_figure,
    needs_lines,
    store,
)

if TYPE_CHECKING:
    from fin.audit.logger import Run

TOLERANCE = {"unit_sanity": "cross_document", "pbt_tie": "cash_flow"}
TOLERANCE_RULES = {
    "balance_sheet": "tolerance_balance_sheet",
    "subtotal": "tolerance_subtotal",
    "cash_flow": "tolerance_cash_flow",
    "cross_document": "tolerance_cross_document",
}
PBT_TIE = ("pbt_tie", "pbt", "cf_pbt", "cash flow profit before tax vs P&L profit before tax")
UNIT_FACTORS = sorted(
    {a / b for a in RUPEES_PER_UNIT.values() for b in RUPEES_PER_UNIT.values() if a > b}
)
SUBTOTAL_STATEMENTS = ("balance_sheet", "profit_and_loss", "cash_flow")
BELOW_EXPENDITURE = (
    ("finance_cost", "depreciation"),
    ("finance_cost",),
    ("depreciation",),
)
EITHER_SIGN = frozenset({"exceptional_items", "extraordinary_items"})
PAIRS = (
    (
        "balance_sheet",
        "total_equity_and_liabilities",
        "total_assets",
        "total assets vs total equity and liabilities",
    ),
    ("cash_flow", "cash", "closing_cash", "cash flow closing cash vs balance-sheet cash"),
)
OVERDRAFT = "cf_overdraft_in_cash"
OUTSIDE_SUBTOTALS = re.compile(
    r"\bper (?:equity )?share\b|\bbasic\b|\bdiluted\b|\bface value\b|\bnominal value\b"
    r"|\bnumber of (?:equity )?shares\b|\battributable to\b"
    r"|\bpaid up\b|\bshare capital\b|\bother equity\b"
)

MEMO_LINES = re.compile(
    r"^(?:adjusted )?ebitda\b|^gross (?:profit|margin)\b"
    r"|\b(?:profit|net|pbt|pat|operating) margin\b"
    r"|\b(?:number|no) of employees\b|^headcount\b|\bgrowth\b"
)

Key = tuple[str, str]
NotRunHook = Callable[[str, Key | None, str, str], None]


@dataclass(frozen=True)
class Result:
    check_name: str
    period: str
    scope: str
    expected: Decimal
    actual: Decimal
    tolerance: Decimal
    passed: bool
    message: str
    accounts: tuple[str, ...] = ()
    lines: tuple[tuple[str, Decimal], ...] = ()
    other_doc_id: int | None = None
    other_file: str | None = None


def _figures(con: duckdb.DuckDBPyConnection, doc_id: int) -> dict[Key, dict[str, Decimal]]:
    """{(period, scope): {account: value}} for the confirmed facts of one document."""
    figures: dict[Key, dict[str, Decimal]] = {}
    rows = con.execute(
        "SELECT period, scope, account, value FROM document_facts WHERE doc_id = ?", [doc_id]
    ).fetchall()
    for year, scope, account, value in rows:
        figures.setdefault((year, scope), {})[account] = value
    return figures


def _unmapped(con: duckdb.DuckDBPyConnection, doc_id: int) -> dict[tuple[str, str, str], int]:
    """{(period, scope, statement): number of facts without a confirmed account that could be
    part of a subtotal} (see OUTSIDE_SUBTOTALS; nil lines are left out too)."""
    rows = con.execute(
        "SELECT f.period, f.scope, r.statement, r.section, r.raw_label FROM facts f "
        "JOIN raw_values r USING (raw_id) "
        "WHERE f.doc_id = ? AND (f.account IS NULL OR NOT f.confirmed) AND f.value <> 0",
        [doc_id],
    ).fetchall()
    counts: dict[tuple[str, str, str], int] = {}
    for year, scope, statement, section, label in rows:
        text = f"{normalize_label(label)} / {normalize_label(section)}"
        outside = OUTSIDE_SUBTOTALS.search(text) or MEMO_LINES.search(normalize_label(label))
        if statement == "profit_and_loss" and outside:
            continue
        counts[(year, scope, statement)] = counts.get((year, scope, statement), 0) + 1
    return counts


def _printed_units(
    con: duckdb.DuckDBPyConnection, doc_id: int, tree: dict[str, Account]
) -> dict[str, Decimal]:
    """{statement: the smallest step its figures are printed in, in rupees} (0.01 lakh is 1,000),
    per-share figures left out."""
    rows = con.execute(
        "SELECT r.statement, min(r.rupees_per_unit::DECIMAL(20, 0)), "
        "max(length(rtrim(regexp_extract(r.raw_value_text, '\\.(\\d+)', 1), '0'))) "
        "FROM facts f JOIN raw_values r USING (raw_id) WHERE f.doc_id = ? AND f.confirmed "
        "AND f.account NOT IN (SELECT unnest(?)) GROUP BY r.statement",
        [doc_id, [a for a, info in tree.items() if info.unit != "rupees"]],
    ).fetchall()
    return {statement: Decimal(unit).scaleb(-places) for statement, unit, places in rows}


def _compare(
    check: str,
    key: Key,
    expected: Decimal,
    actual: Decimal,
    tolerances: dict[str, Decimal],
    what: str,
    accounts: tuple[str, ...],
    lines: tuple[tuple[str, Decimal], ...] = (),
    printed_unit: Decimal = Decimal(0),
) -> Result:
    rounding = printed_unit * (len(lines) + 1) / 2
    tolerance = max(tolerances[TOLERANCE.get(check, check)], rounding)
    difference = actual - expected
    passed = abs(difference) <= tolerance
    period, scope = key
    message = (
        f"{period} {scope}: {what}: expected ₹{expected:,}, actual ₹{actual:,}, "
        f"difference ₹{difference:,}, tolerance ₹{tolerance:,}"
    )
    return Result(
        check, period, scope, expected, actual, tolerance, passed, message, accounts, lines
    )


def _lines(
    account: str,
    values: dict[str, Decimal],
    children: dict[str, list[str]],
    tree: dict[str, Account],
    flip: frozenset[str] = frozenset(),
) -> tuple[tuple[str, Decimal], ...]:
    """The lines that add up to `account`, as (account, value with its sign): each child as
    reported, or, when the document does not show it, its own lines. Empty when the document shows
    none of them. The accounts in `flip` are added with the opposite of their dictionary sign."""
    lines: list[tuple[str, Decimal]] = []
    for child in children.get(account, []):
        sign = tree[child].sign
        if sign is None:
            raise UnexpectedError(f"account {child} is under {account} but has no sign")
        if child in flip:
            sign = -sign
        if child in values:
            lines.append((child, sign * values[child]))
        else:
            below = _lines(child, values, children, tree, flip)
            lines += [(line, sign * value) for line, value in below]
    return tuple(lines)


def _total(lines: tuple[tuple[str, Decimal], ...]) -> Decimal:
    return sum((value for _, value in lines), Decimal(0))


def _subtotal(
    key: Key,
    account: str,
    values: dict[str, Decimal],
    children: dict[str, list[str]],
    tree: dict[str, Account],
    tolerances: dict[str, Decimal],
    printed_unit: Decimal,
) -> Result | None:
    """Check one reported subtotal against the sum of its lines; None when it has none. When that
    fails and the lines include exceptional or extraordinary items, try them added instead."""
    lines = _lines(account, values, children, tree)
    if not lines:
        return None
    below, i = [account], 0
    while i < len(below):
        below += children.get(below[i], [])
        i += 1
    what = f"{account} vs the sum of its lines"
    used, actual = tuple(below), values[account]
    result = _compare(
        "subtotal", key, _total(lines), actual, tolerances, what, used, lines, printed_unit
    )
    if result.passed or not EITHER_SIGN & values.keys():
        return result
    added = _lines(account, values, children, tree, EITHER_SIGN)
    if _total(added) == _total(lines):
        return result
    what += " (exceptional or extraordinary items printed as a gain and added)"
    alternative = _compare(
        "subtotal", key, _total(added), actual, tolerances, what, used, added, printed_unit
    )
    return alternative if alternative.passed else result


def _expenditure(
    key: Key,
    values: dict[str, Decimal],
    children: dict[str, list[str]],
    tree: dict[str, Account],
    tolerances: dict[str, Decimal],
    printed_unit: Decimal,
) -> Result | None:
    """The check of a total expenditure printed above finance cost or depreciation (a management
    P&L): it ties without them. None when it ties with them, or with neither."""
    total, lines = values.get("total_expenses"), _lines("total_expenses", values, children, tree)
    if total is None:
        return None
    for below in ((), *BELOW_EXPENDITURE):
        kept = tuple(line for line in lines if line[0] not in below)
        what = f"total_expenses vs the sum of its lines, printed before {' and '.join(below)}"
        result = _compare(
            "subtotal", key, _total(kept), total, tolerances, what, ("total_expenses",), kept,
            printed_unit,
        )  # fmt: skip
        if kept and result.passed:
            return result if below else None
    return None


def _missing_reason(missing: list[str], values: dict[str, Decimal]) -> str:
    reason = f"no confirmed {' or '.join(missing)} figure"
    if "cash" in missing and "cash_and_bank_balances" in values:
        reason += (
            " (the balance sheet shows cash and bank balances, which also hold other bank balances)"
        )
    return reason


def _children(tree: dict[str, Account]) -> dict[str, list[str]]:
    """Each account's child accounts, in dictionary order."""
    children: dict[str, list[str]] = {}
    for account, info in tree.items():
        if info.parent is not None:
            children.setdefault(info.parent, []).append(account)
    return children


def _in_document(
    not_run: NotRunHook,
    figures: dict[Key, dict[str, Decimal]],
    unmapped: dict[tuple[str, str, str], int],
    tree: dict[str, Account],
    tolerances: dict[str, Decimal],
    printed_units: dict[str, Decimal],
) -> list[Result]:
    children = _children(tree)
    results = []
    for key, values in sorted(figures.items()):
        results += _pair_checks(key, values, tolerances, not_run)
        for statement in SUBTOTAL_STATEMENTS:
            lines = unmapped.get((*key, statement), 0)
            if lines:
                reason = f"{lines} {statement} line(s) have no confirmed account"
                not_run("subtotal", key, reason, needs_lines(lines, statement, key))
                continue
            step = printed_units.get(statement, Decimal(0))
            shown = {a: v for a, v in values.items() if tree[a].statement == statement}
            before = _expenditure(key, shown, children, tree, tolerances, step)
            if before is not None:
                results.append(before)
                del shown["total_expenses"]
            for account in sorted(shown):
                result = _subtotal(key, account, shown, children, tree, tolerances, step)
                if result is not None:
                    results.append(result)
    return results


def _pair_checks(
    key: Key,
    values: dict[str, Decimal],
    tolerances: dict[str, Decimal],
    not_run: NotRunHook,
) -> list[Result]:
    """The PAIRS checks (two accounts that must agree) for one period and scope; a check whose
    accounts are not both confirmed is reported through `not_run` instead."""
    results = []
    for check, expected, actual, what in PAIRS:
        missing = [account for account in (expected, actual) if account not in values]
        if missing:
            reason = _missing_reason(missing, values)
            not_run(check, key, reason, needs_figure(missing, key))
            continue
        pair, value, lines = (expected, actual), values[expected], ()
        overdraft = values.get(OVERDRAFT) if check == "cash_flow" else None
        if overdraft is not None:
            lines = ((expected, value), (OVERDRAFT, -abs(overdraft)))
            value, what = _total(lines), f"{what} less bank overdrafts"
        results.append(_compare(check, key, value, values[actual], tolerances, what, pair, lines))
    return results + _pbt_tie(key, values, tolerances, not_run)


def _pbt_tie(
    key: Key, values: dict[str, Decimal], tolerances: dict[str, Decimal], not_run: NotRunHook
) -> list[Result]:
    """The cash flow's profit before tax against the P&L's, when the cash flow prints one."""
    check, expected, actual, what = PBT_TIE
    if actual not in values:
        return []
    if expected not in values:
        not_run(check, key, _missing_reason([expected], values), needs_figure([expected], key))
        return []
    pair = (expected, actual)
    return [_compare(check, key, values[expected], values[actual], tolerances, what, pair)]


def _across_documents(
    not_run: NotRunHook,
    con: duckdb.DuckDBPyConnection,
    doc_id: int,
    figures: dict[Key, dict[str, Decimal]],
    tolerances: dict[str, Decimal],
) -> list[Result]:
    others = con.execute(
        "SELECT d.doc_id, d.file_name, x.period, x.scope, x.account, x.value "
        "FROM document_facts x JOIN documents d USING (doc_id) "
        "WHERE d.status = 'loaded' AND x.doc_id <> ? AND NOT EXISTS ("
        "  SELECT 1 FROM findings f JOIN documents me ON me.doc_id = ? "
        "  WHERE f.doc_id = x.doc_id AND f.other_sha256 = me.sha256 "
        "  AND f.check_name IN ('cross_document', 'unit_sanity') "
        "  AND f.status IN ('open', 'accepted') AND f.period = x.period "
        "  AND f.scope = x.scope AND f.label = x.account) ORDER BY ALL",
        [doc_id, doc_id],
    ).fetchall()
    results = []
    for other_doc, other_file, year, scope, account, expected in others:
        actual = figures.get((year, scope), {}).get(account)
        if actual is None:
            continue
        what, key = f"{account} vs {other_file}", (year, scope)
        result = _compare("cross_document", key, expected, actual, tolerances, what, (account,))
        if not result.passed and _unit_factor(expected, actual, result.tolerance):
            what = f"{account} vs {other_file} differs by a unit factor"
            result = _compare("unit_sanity", key, expected, actual, tolerances, what, (account,))
        results.append(replace(result, other_doc_id=other_doc, other_file=other_file))
    if not results:
        not_run(CROSS_DOCUMENT, None, NO_OTHER_DOCUMENT, OTHER_DOCUMENT)
    return results


def _unit_factor(a: Decimal, b: Decimal, tolerance: Decimal) -> bool:
    """True when the larger of a and b is a unit factor times the smaller (within tolerance)."""
    if a == 0 or b == 0 or (a > 0) != (b > 0):
        return False
    small, big = sorted((abs(a), abs(b)))
    return any(abs(big - small * factor) <= tolerance for factor in UNIT_FACTORS)


def tolerances(con: duckdb.DuckDBPyConnection) -> dict[str, Decimal]:
    """Each check's tolerance in rupees: its playbook rule as the company database holds it."""
    return {
        check: cast(Decimal, read_rule(con, name).value) for check, name in TOLERANCE_RULES.items()
    }


def validate_document(
    run: "Run", company: str, con: duckdb.DuckDBPyConnection, doc_id: int
) -> list[dict[str, Any]]:
    """Run every gate on the staged document `doc_id`, record each result and the checks that did
    not run (`fin.validate.not_run`), and return the failed checks as findings
    (`fin.validate.finding_rows`)."""
    found = tolerances(con)
    row = con.execute("SELECT file_name FROM documents WHERE doc_id = ?", [doc_id]).fetchone()
    assert row is not None
    file_name = row[0]
    file = f"{company}/{file_name}"
    skipped: list[NotRun] = []

    def not_run(check: str, key: Key | None, reason: str, needs: str) -> None:
        if key is None:
            message = f"{check} and unit_sanity checks not run: {reason}"
        else:
            message = f"{check} check not run for {key[0]} {key[1]}: {reason}"
        run.event("validate", message, level="warning", file=file)
        skipped.append(NotRun(check, *(key or (None, None)), reason, needs))

    figures = _figures(con, doc_id)
    tree = load_accounts(run.root)
    printed_units = _printed_units(con, doc_id, tree)
    results = _in_document(not_run, figures, _unmapped(con, doc_id), tree, found, printed_units)
    results += _across_documents(not_run, con, doc_id, figures, found)
    store(con, run.run_id, doc_id, skipped)

    failures = []
    for result in results:
        code = None if result.passed else CODES[result.check_name]
        run.record(
            "validation_results",
            {
                "company": company,
                "doc_id": str(doc_id),
                "file_name": file_name,
                "check_name": result.check_name,
                "fiscal_year": result.period,
                "scope": result.scope,
                "expected": result.expected,
                "actual": result.actual,
                "tolerance": result.tolerance,
                "passed": result.passed,
                "error_code": code,
                "message": result.message,
            },
        )
        if not result.passed:
            failures.append(result)
            run.event("validate", result.message, level="warning", code=code, file=file)
    failures.sort(key=lambda r: list(CODES).index(r.check_name))
    reviewed = reviewed_mappings(run.root)
    found = [finding(con, doc_id, file_name, r, reviewed) for r in failures]
    return found + not_read_findings(con, doc_id, file_name)

"""A document's figures against the other loaded documents (docs/product.md, "Which document is
current"): the cross_document (E404) and unit_sanity (E405) checks.

For each statement, period and scope the document is compared with one other document: the one
whose figures are used without it (`statement_documents`). The lines over the tolerance become one
finding per other document, period and scope; its lines are read when it is shown, from the view
`document_differences`. A restatement is E404 and never holds a document. When most lines of a
statement differ by exactly a unit factor (the ratio of two units fin reads, such as 100 for crores
vs lakhs) the statement's unit is wrong: E405, which holds the document unless the document is
audited and the other is not (`fin.findings`). A pair that already has an open or accepted finding
on the other document is not reported again from this side."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import duckdb

from fin.extract.units import RUPEES_PER_UNIT
from fin.validate.finding_rows import mappings_behind

if TYPE_CHECKING:
    from fin.validate.gates import Key, Result

UNIT_FACTORS = sorted(
    {a / b for a in RUPEES_PER_UNIT.values() for b in RUPEES_PER_UNIT.values() if a > b}
)
CODES = {"cross_document": "E404", "unit_sanity": "E405"}
HEADLINES = ("revenue", "pbt", "pat", "total_assets", "total_equity", "cfo")
NAMED = 3

_OTHERS = """
SELECT x.statement, x.period, x.scope, x.account, x.value, d.doc_id, d.file_name, d.sha256
FROM (
    SELECT * FROM statement_documents WHERE doc_id <> $doc_id
    QUALIFY place = min(place) OVER (PARTITION BY statement, period, scope)
) o
JOIN document_facts x
    ON x.doc_id = o.doc_id AND x.statement = o.statement AND x.period = o.period
    AND x.scope = o.scope
JOIN documents d ON d.doc_id = o.doc_id
WHERE NOT EXISTS (
    SELECT 1 FROM findings f JOIN documents me ON me.doc_id = $doc_id
    WHERE f.doc_id = o.doc_id AND f.other_sha256 = me.sha256
        AND f.check_name IN ('cross_document', 'unit_sanity')
        AND f.status IN ('open', 'accepted') AND f.period = o.period AND f.scope = o.scope)
ORDER BY ALL
"""


@dataclass(frozen=True)
class Other:
    doc_id: int
    file_name: str
    sha256: str


Compare = Callable[[str, "Key", Decimal, Decimal, str, str], "Result"]


def compared(
    con: duckdb.DuckDBPyConnection,
    doc_id: int,
    figures: dict["Key", dict[str, Decimal]],
    compare: Compare,
) -> list[tuple[Other, "Result"]]:
    """Every figure of the document that the other document of its statement has too, compared
    with `compare`(check, key, expected, actual, what, account)."""
    statements: dict[tuple[Any, ...], list[Result]] = defaultdict(list)
    for statement, period, scope, account, expected, *other in con.execute(
        _OTHERS, {"doc_id": doc_id}
    ).fetchall():
        key = (period, scope)
        actual = figures.get(key, {}).get(account)
        if actual is not None:
            what = f"{account} vs {other[1]}"
            result = compare("cross_document", key, expected, actual, what, account)
            statements[(statement, key, Other(*other))].append(result)
    return [
        (group[2], result) for group, results in statements.items() for result in _checked(results)
    ]


def _checked(results: list["Result"]) -> list["Result"]:
    """One statement's comparisons, as unit_sanity when most of its lines are off by a unit
    factor."""
    if 2 * sum(_unit_factor(r) for r in results) <= len(results):
        return results
    return [r if r.passed else replace(r, check_name="unit_sanity") for r in results]


def _unit_factor(r: "Result") -> bool:
    """True when the larger figure is a unit factor times the smaller (within tolerance)."""
    if r.passed or r.expected == 0 or r.actual == 0 or (r.expected > 0) != (r.actual > 0):
        return False
    small, big = sorted((abs(r.expected), abs(r.actual)))
    return any(abs(big - small * factor) <= r.tolerance for factor in UNIT_FACTORS)


def findings(
    con: duckdb.DuckDBPyConnection,
    doc_id: int,
    file_name: str,
    results: list[tuple[Other, "Result"]],
    reviewed: dict[int, tuple[str, str]],
) -> list[dict[str, Any]]:
    """The failed comparisons as finding rows: one per check, other document, period and scope;
    `difference` is the largest line's, the amount of a query raised on it."""
    groups: dict[tuple[str, Other, str, str], list[Result]] = defaultdict(list)
    for other, r in results:
        if not r.passed:
            groups[(r.check_name, other, r.period, r.scope)].append(r)
    return [
        {
            "doc_id": doc_id,
            "file_name": file_name,
            "check_name": check,
            "code": CODES[check],
            "finding": "differ",
            "scope": scope,
            "period": period,
            "difference": max((r.expected - r.actual for r in failed), key=abs),
            "other_file": other.file_name,
            "other_sha256": other.sha256,
            "message": f"{period} {scope}: {_message(check, other, file_name, failed)}",
            "mappings": mappings_behind(
                con,
                doc_id,
                replace(failed[0], accounts=sum((r.accounts for r in failed), ())),
                reviewed,
            ),
        }
        for (check, other, period, scope), failed in groups.items()
    ]


def _message(check: str, other: Other, file_name: str, failed: list["Result"]) -> str:
    def weight(r: "Result") -> tuple[int, Decimal, str]:
        account = r.accounts[0]
        place = HEADLINES.index(account) if account in HEADLINES else len(HEADLINES)
        return place, -abs(r.actual - r.expected), account

    lines = "; ".join(
        f"{r.accounts[0]} ₹{r.expected:,} -> ₹{r.actual:,}"
        for r in sorted(failed, key=weight)[:NAMED]
    )
    total = sum((abs(r.actual - r.expected) for r in failed), Decimal(0))
    how = "by a unit factor (a wrong unit)" if check == "unit_sanity" else "over the tolerance"
    count = "1 line differs" if len(failed) == 1 else f"{len(failed)} lines differ"
    return f"{count} {how}, {other.file_name} -> {file_name}: {lines}" + (
        f"; ... (₹{total:,} in all)" if len(failed) > NAMED else ""
    )

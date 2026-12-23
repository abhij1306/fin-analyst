"""The commands at a real deal's size, without timing anything: the number of SQL statements they
run does not grow with the number of invoices, and the indexed bank matching leaves no
receipt and invoice its rule, applied to every one of each, would pair."""

import random
import re
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from fin.config import load_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.sources import ingest_source
from fin.paths import company_db_path
from fin.reconcile import bank_match, items, run_new
from fin.reconcile.bank_match import Invoice, Receipt
from fin.reconcile.recast_run import run_recast
from fin.services.state import state
from tests.engagement_root import new_folder, open_engagement
from tests.helpers import run
from tests.register_fixtures import sales_line, write_registers
from tests.tally_fixtures import CUSTOMERS

UNDATED = {"Service Start Date": None, "Service End Date": None, "Invoice Date": "01-06-2024"}
D = Decimal


class Counting:
    """A connection that counts the statements run on it in `seen`."""

    def __init__(self, con: duckdb.DuckDBPyConnection, seen: list[str]) -> None:
        self._con, self._seen = con, seen

    def execute(self, sql: str, *args: Any) -> duckdb.DuckDBPyConnection:
        self._seen.append(sql)
        return self._con.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    statements: list[str] = []
    real = duckdb.connect
    monkeypatch.setattr(duckdb, "connect", lambda *a, **k: Counting(real(*a, **k), statements))
    yield statements


def _bank_lines(root: Path, count: int) -> None:
    """A statement with a receipt of each second invoice (its number in the remarks), and one no
    invoice explains for each other one."""
    with connect(company_db_path(root, "acme"), write=True) as con:
        con.execute(
            "INSERT INTO source_files (file_id, engagement_id, kind, file_name, sha256, "
            "archive_path, period, period_start, period_end, basis, profile, status, run_id, "
            "ingested_at) VALUES (90, 1, 'bank', 'bank.xlsx', 'b', 'x', 'FY25', "
            "DATE '2024-04-01', DATE '2025-03-31', 'audited', 'p', 'loaded', 'r0', now())"
        )
        con.execute(
            'INSERT INTO bank_lines (file_id, sheet, "row", bank, account, currency, txn_date, '
            "remarks, debit, credit, run_id) SELECT 90, 'S', i, 'axis', '1', 'INR', "
            "DATE '2024-07-01', CASE WHEN i % 2 = 0 THEN 'NEFT INV-' || (1000 + i) ELSE 'x' END, "
            "0, CASE WHEN i % 2 = 0 THEN 150000 + i ELSE 990000 + i END, 'r0' "
            "FROM range(10, 10 + ?) t(i)",
            [count],
        )


def _statements(root: Path, count: int, seen: list[str]) -> dict[str, int]:
    """How many statements each step runs on a register of `count` invoices without service
    dates."""
    new_folder(root)
    ensure_database(company_db_path(root, "acme"), "company")
    open_engagement(root)
    register = write_registers(
        root / "reg.xlsx",
        sales_extra=[
            sales_line(n, CUSTOMERS[n % 2], 150000 + n, **UNDATED) for n in range(10, 10 + count)
        ],
    )
    found: dict[str, int] = {}

    def step(name: str, work: Any) -> Any:
        before = len(seen)
        result = work()
        found[name] = len(seen) - before
        return result

    step("ingest", lambda: ingest_source(
        run(root), load_config(root), "acme", register, "registers", None))  # fmt: skip
    _bank_lines(root, count)
    [recast] = step("recast", lambda: run_recast(run(root), "acme", None))
    [bank] = step("reconcile", lambda: run_new(run(root), "acme", "bank_vs_invoices", None))
    step("status", lambda: state(run(root), "acme"))
    undated = [x["item_id"] for x in recast["lines"] if x["kind"] == "undated" and x["needs_query"]]
    assert len(undated) == count
    assert len([x for x in bank["lines"] if x["needs_query"]]) >= count
    query, _ = step("raise", lambda: items.raise_from_items(run(root), "acme", undated, "Dates?"))
    step("reconcile again", lambda: run_recast(run(root), "acme", None))
    with connect(company_db_path(root, "acme")) as con:
        [(held,)] = con.execute(
            "SELECT count(*) FROM query_items WHERE query_id = ?", [query["query_id"]]
        ).fetchall()
    assert held == count
    return found


def test_the_number_of_statements_does_not_grow_with_the_invoices(
    tmp_path: Path, seen: list[str]
) -> None:
    small, large = (_statements(tmp_path / f"d{n}", n, seen) for n in (20, 400))
    assert {step for step in small if large[step] > small[step] + 5} == set(), (small, large)


WORDS = [
    "NEFT",
    "INV-1",
    "INV-12",
    "1-24",
    "A/1",
    "A/1/2",
    "a/1",
    "INV-1-24",
    "X9",
    "9",
    "ACME-LTD",
]


def _regex_named(text: str, number: str) -> bool:
    pattern = rf"(?<![A-Z0-9]){re.escape(number.upper())}(?![A-Z0-9])"
    return re.search(pattern, text.upper()) is not None


@pytest.mark.parametrize("seed", range(40))
def test_the_index_pairs_all_the_rule_pairs(seed: int) -> None:
    rnd = random.Random(seed)  # noqa: S311
    parties = (None, "C1", "C2")
    start = date(2024, 4, 1)
    invoices = [
        Invoice((1, "S", i), start + timedelta(days=rnd.randrange(90)), currency, D(amount),
                D(amount * 80), rnd.choice(parties), rnd.choice(WORDS), rnd.choice((None, D(8))))
        for i in range(25)
        for currency, amount in [(rnd.choice(("INR", "USD")), rnd.choice((1, 2)))]
    ]  # fmt: skip
    receipts = [
        Receipt((2, "B", i), start + timedelta(days=rnd.randrange(120)),
                rnd.choice(("INR", "USD", "EUR")), D(rnd.choice(("1", "2", "80.00", "88", "168"))),
                rnd.choice(parties), rnd.choice(" -/_").join(rnd.choices(WORDS, k=3)))
        for i in range(25)
    ]  # fmt: skip
    numbers = {i.number.upper() for i in invoices}
    lengths = {len(n) for n in numbers}
    for r in receipts:
        found = bank_match.tokens(r.text, lengths) & numbers
        assert found == {n for n in numbers if _regex_named(r.text, n)}

    def pays(r: Receipt, i: Invoice, terms: bank_match.Terms) -> bool:
        return (
            r.party == i.party
            and 0 <= (r.day - i.day).days <= 60
            and bank_match.agrees(terms, r.amount, r.currency, (i,))
        )

    pool = bank_match._Pool(receipts, invoices, 60)
    usual = pool.singles()
    assert all(g.terms and pays(g.receipts[0], g.invoices[0], g.terms) for g in pool.groups)
    left = [(r, i) for r in pool.receipts.values() for i in pool.invoices.values()]
    assert not [1 for r, i in left for t in usual.get(r.party or "", ()) if pays(r, i, t)]

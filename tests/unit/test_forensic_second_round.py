"""The second test round's forensic findings (FO-1 to FO-18,
docs/test-run/2026-11-29-second-round.md), each on synthetic data: blank voucher numbers,
unclassified ledgers, a bounded gap test, voucher types in any case, cash words, newest-first
statements, own transfers and duplicates (owner decision 6), a flag's identity for queries and
findings, and account numbers in file names (owner decision 5)."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path
from time import monotonic

import duckdb
import pytest

from fin.actor import USER
from fin.audit.errors import ForensicSettingInvalid
from fin.audit.logger import Run
from fin.cli.forensic import status_lines
from fin.config import write_default_config
from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.diligence.bank_mask import account_masker, mask_tree
from fin.diligence.export_data import Unmasker
from fin.fdd import finding_flags
from fin.forensic import registry, settings
from fin.forensic import run as forensic_run
from fin.forensic.bank import Bank, BankLine, Statement, chain_opening, oldest_first
from fin.forensic.books import Books, Context, Line
from fin.forensic.families.bank_flows import bank_cash, bank_own_transfer
from fin.forensic.families.bank_rows import bank_balance_chain, bank_date_order, bank_duplicate
from fin.forensic.families.journal_lines import je_duplicate, je_round
from fin.forensic.families.journal_vouchers import je_gap, je_unusual_pair
from fin.forensic.registry import Flag, ForensicTest, Outcome
from fin.forensic.run import _outcome, carry_findings, flag_key
from fin.forensic.status import LINKS
from fin.metrics.export import refresh_analytics
from fin.paths import analytics_db_path, audit_db_path, company_db_path, config_path
from tests.unit.question_fixtures import make_root

FY25 = (date(2024, 4, 1), date(2025, 3, 31))
ZERO = Decimal(0)
THRESHOLD = Decimal(100000)


def values(**changed: object) -> dict[str, object]:
    return {**settings.values({}, "acme"), **changed}


def jline(row: int, ledger: str, day: date, debit: int = 0, credit: int = 0, **kw: object) -> Line:
    return Line(
        1, "lv.xlsx", "LV", row, ledger, day, kw.get("kind", "Journal"),  # type: ignore[arg-type]
        kw.get("number"), Decimal(debit), Decimal(credit),  # type: ignore[arg-type]
    )  # fmt: skip


def journal(
    lines: list[Line], accounts: dict[str, str] | None = None, **changed: object
) -> Context:
    books = Books(
        ["FY25"],
        {"FY25": (1, "lv.xlsx", *FY25)},
        {"FY25": lines},
        {},
        accounts or {},
        "h",
        {"FY25": {"ledger_vouchers"}},
    )
    return Context(books, "FY25", values(**changed), THRESHOLD, 90)


def test_fo1_two_vouchers_with_no_number_are_duplicates_and_fo2_names_them_as_filed() -> None:
    day = date(2025, 2, 12)
    lines = [
        jline(170, "Rent", day, debit=130000),
        jline(171, "Rent", day, debit=130000),
        jline(172, "Hosting", date(2025, 2, 13), credit=130000),
        jline(173, "Hosting", date(2025, 2, 13), credit=130000, number="DJ-1"),
    ]

    flags = je_duplicate(journal(lines)).flags

    assert [f.row for f in flags] == [170, 171, 172, 173]
    assert flags[0].reason == (
        "the same debit of ₹130,000.00 to this ledger on 12-Feb-2025 as a Journal voucher with no "
        "number"
    )
    assert flags[3].reason.endswith("as a Journal voucher with no number")
    assert flags[2].reason.endswith("as Journal DJ-1")


def test_fo2_a_voucher_with_no_type_is_named_without_none() -> None:
    day = date(2025, 2, 17)
    lines = [
        jline(2, "Rent", day, debit=200000, number="BT-1", kind=None),
        jline(3, "Rent", day, debit=200000, number="BT-2", kind=None),
    ]

    [first, _] = je_duplicate(journal(lines)).flags

    assert first.reason.endswith("as voucher BT-2 (no type)")
    assert "None" not in first.reason


def test_fo3_a_test_says_how_many_ledgers_it_could_not_classify() -> None:
    day = date(2024, 6, 3)
    lines = [
        jline(2, "Customer A", day, debit=260000, number="S1"),
        jline(3, "Rent", day, credit=260000, number="S1"),
        jline(4, "Customer C", day, debit=260000, number="S3"),
        jline(5, "Rent", day, credit=260000, number="S3"),
    ]
    accounts = {"Customer A": "trade_receivables", "Rent": "rent"}
    ctx = journal(lines, accounts)

    outcome = _outcome(registry.tests()["je_sensitive"], ctx, ctx.books)

    assert [f.ledger for f in outcome.flags] == ["Customer A"]
    assert outcome.needs == (
        "a confirmed mapping for 1 ledger(s) on 1 line(s) of FY25: the test could not classify them"
    )


def test_fo3_a_test_that_reads_no_account_says_nothing_of_mappings() -> None:
    day = date(2024, 6, 3)
    ctx = journal([jline(2, "Customer C", day, debit=1000000, number="S3")])

    assert _outcome(registry.tests()["je_round"], ctx, ctx.books).needs is None


def series(numbers: list[int], prefix: str = "SV/", width: int = 3) -> Context:
    day = date(2024, 6, 1)
    return journal(
        [jline(n, "Sales", day, debit=1000, number=f"{prefix}{n:0{width}d}") for n in numbers]
    )


def test_fo10_a_run_of_missing_numbers_is_one_flag_naming_the_range_and_count() -> None:
    present = [n for n in range(1, 41) if not 10 <= n <= 14 and n != 30]

    outcome = je_gap(series(present))

    assert [f.voucher_no for f in outcome.flags] == ["SV/010 to SV/014", "SV/030"]
    assert outcome.flags[0].reason == (
        "Journal SV/010 to SV/014 (5 numbers) are missing from a series of 34 numbers "
        "(SV/001 to SV/040)"
    )
    assert outcome.flags[1].reason.startswith("Journal SV/030 is missing from")


def test_fo10_a_mistyped_number_makes_the_series_too_sparse_and_does_not_hang() -> None:
    present = [*range(1, 25), 12345678]

    started = monotonic()
    outcome = je_gap(series(present, width=3))
    elapsed = monotonic() - started

    assert elapsed < 1
    assert outcome.flags == []
    assert outcome.outcome == "ran"
    assert outcome.population == 0
    assert outcome.needs == (
        "a denser Journal series SV/001 to SV/12345678: 25 numbers with 12345653 missing between "
        "them, too sparse to test for gaps"
    )


def test_fo10_one_test_failing_keeps_the_runs_stored_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_default_config(tmp_path)
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        con.execute(
            "INSERT INTO engagement (engagement_id, periods, query_threshold, status, "
            "opened_run_id, opened_at) VALUES (1, 'FY25', 100000, 'open', 'r', now())"
        )

    def boom(ctx: Context) -> Outcome:
        raise RuntimeError("a test exploded")

    fine = ForensicTest("je_fine", "runs", (), lambda ctx: Outcome(population=3), kinds=())
    broken = ForensicTest("je_boom", "fails", (), boom, kinds=())
    monkeypatch.setattr(forensic_run, "tests", lambda: {"je_fine": fine, "je_boom": broken})

    with pytest.raises(RuntimeError):
        forensic_run.run_tests(Run("t", {}, tmp_path), tmp_path, "acme")

    with connect(path) as con:
        kept = con.execute("SELECT test, outcome, population FROM forensic_runs").fetchall()
    assert kept == [("je_fine", "ran", 3)]


def test_fo11_journal_types_match_in_any_case() -> None:
    line = jline(2, "Rent", date(2024, 6, 3), debit=1000000, number="JV/1")

    assert len(je_round(journal([line], journal_types=("journal",))).flags) == 1


def test_fo11_a_journal_type_nothing_matches_is_named() -> None:
    lines = [jline(2, "Rent", date(2024, 6, 3), debit=1000000, number="P/1", kind="Payment")]
    ctx = journal(lines, journal_types=("Jrnl",))

    outcome = _outcome(registry.tests()["je_round"], ctx, ctx.books)

    assert (outcome.outcome, outcome.population) == ("ran", 0)
    assert outcome.needs == (
        "a voucher of a journal_types type (Jrnl) in FY25: none matched; its types are Payment"
    )


START, END = FY25


def bline(row: int, day: date, remarks: str = "NEFT", **kw: object) -> BankLine:
    return BankLine(
        int(kw.get("file_id", 1)), str(kw.get("file_name", "s1.xlsx")), "Statement", None, row,  # type: ignore[arg-type]
        str(kw.get("account", "ACCT-0001")), day, remarks, str(kw.get("reference", "")),
        Decimal(kw.get("debit", 0)), Decimal(kw.get("credit", 0)),  # type: ignore[arg-type]
        None if kw.get("balance") is None else Decimal(kw["balance"]), None,  # type: ignore[arg-type]
    )  # fmt: skip


def statement(lines: list[BankLine], file_id: int = 1, opening: int = 0) -> Statement:
    account = lines[0].account if lines else "ACCT-0001"
    name = lines[0].file_name if lines else "s1.xlsx"
    return Statement(file_id, name, "FY25", account, START, END, Decimal(opening), tuple(lines))


def bank(statements: list[Statement], **changed: object) -> Context:
    books = Books(
        ["FY25"], {}, {}, {}, {}, "h", {"FY25": {"bank"}},
        bank=Bank(statements, {"FY25": (START, END)}), bank_hash="b",
    )  # fmt: skip
    return Context(books, "FY25", values(**changed), THRESHOLD, 90)


def test_fo12_spelled_out_cash_words_count_and_self_help_does_not() -> None:
    day = date(2025, 2, 3)
    rows = [
        bline(14, day, "CASH DEPOSIT BRANCH", credit=200000),
        bline(15, day, "BY CASH WITHDRAWAL", debit=100000),
        bline(16, day, "SELF-HELP GROUP DONATION", debit=120000),
        bline(17, day, "ATMA CLINIC PAYMENT", debit=150000),
        bline(18, day, "CASH WITHDRAWAL SELF", debit=100000),
        bline(19, day, "CBDT-SELF ASSESSMENT TAX", debit=50000),
    ]

    [flag] = bank_cash(bank([statement(rows)])).flags

    assert flag.reason == (
        "cash on ACCT-0001 in Feb-2025: deposits ₹200,000.00 (1 lines), withdrawals ₹250,000.00 "
        "(3 lines), ₹450,000.00 in all"
    )


def test_fo13_a_statement_printed_newest_first_is_read_oldest_first() -> None:
    printed = [
        bline(2, date(2025, 3, 10), debit=100000, balance=400000),
        bline(3, date(2025, 3, 1), credit=300000, balance=500000),
        bline(4, date(2025, 2, 21), debit=200000, balance=200000),
    ]
    rows = oldest_first(printed)
    ctx = bank([statement(rows, opening=400000)])

    assert [x.row for x in rows] == [4, 3, 2]
    assert bank_date_order(ctx).flags == []
    assert bank_balance_chain(ctx).flags == []
    assert oldest_first(rows) == rows


def test_fo13_a_newest_first_opening_taken_from_the_rows_is_taken_from_the_oldest_row() -> None:
    printed = [
        bline(2, date(2025, 3, 10), debit=100000, balance=400000),
        bline(3, date(2025, 3, 1), credit=300000, balance=500000),
        bline(4, date(2025, 2, 21), debit=200000, balance=200000),
    ]
    from_newest = Decimal(400000 + 100000)

    opening = chain_opening(printed, from_newest, "rows")
    ctx = bank([statement(oldest_first(printed), opening=int(opening))])

    assert opening == Decimal(400000)
    assert bank_balance_chain(ctx).flags == []
    assert chain_opening(printed, Decimal(7), "header") == Decimal(7)


def other_account(side: str) -> Statement:
    there = bline(
        3, date(2025, 2, 21), file_id=2, file_name="s2.xlsx", account="ACCT-0002", **{side: 400000}
    )
    return statement([there], file_id=2)


def test_fo14_an_own_transfer_needs_the_other_side_on_the_other_account() -> None:
    here = bline(2, date(2025, 2, 20), "TRF TO ACCT-0002", debit=400000)

    [flag] = bank_own_transfer(bank([statement([here]), other_account("debit")])).flags
    matched = bank_own_transfer(bank([statement([here]), other_account("credit")]))

    assert "no credit of ₹400,000.00 on ACCT-0002 within 3 days" in flag.reason
    assert matched.flags == []
    assert matched.near_misses == 0


def test_fo15_duplicate_rows_ignore_case_and_surrounding_spaces_in_the_remarks() -> None:
    day = date(2025, 1, 28)
    rows = [
        bline(2, day, "NEFT-Landlord", reference="R1", debit=150000),
        bline(3, day, "neft-landlord ", reference="R1", debit=150000),
        bline(4, day, "NEFT-Landlord", reference="R2", debit=150000),
    ]

    assert [f.row for f in bank_duplicate(bank([statement(rows)])).flags] == [2, 3]


def test_fo8_two_pairs_on_one_line_are_two_flags_with_two_identities() -> None:
    day = date(2024, 6, 3)
    lines = [
        jline(236, "Misc Asset", day, debit=100000, number="UP2"),
        jline(237, "Hosting", day, credit=60000, number="UP2"),
        jline(238, "Vendor X", day, credit=40000, number="UP2"),
    ]
    flags = je_unusual_pair(journal(lines, min_population=3)).flags
    pairs = [f for f in flags if f.row == 236]

    keys = {flag_key("je_unusual_pair", "FY25", f) for f in pairs}

    assert len(pairs) == 2
    assert len(keys) == 2


def test_fo9_a_gap_keeps_its_identity_when_the_series_grows() -> None:
    before = je_gap(series([n for n in range(1, 31) if n != 15])).flags
    after = je_gap(series([n for n in range(1, 32) if n != 15])).flags

    assert before[0].source != after[0].source
    assert flag_key("je_gap", "FY25", before[0]) == flag_key("je_gap", "FY25", after[0])


@pytest.fixture
def con(tmp_path: Path) -> duckdb.DuckDBPyConnection:
    path = tmp_path / "co.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as connection:
        yield connection  # type: ignore[misc]


def store(con: duckdb.DuckDBPyConnection, flags: list[Flag], input_hash: str = "h") -> list[int]:
    (run_id,) = con.execute(
        "INSERT INTO forensic_runs (engagement_id, test, period, outcome, settings, flagged, "
        "over_threshold, near_misses, input_hash, run_id, created_at) VALUES (1, "
        "'je_unusual_pair', 'FY25', 'ran', '{}', 0, 0, 0, ?, 'r', now()) RETURNING forensic_run_id",
        [input_hash],
    ).fetchone()
    return [
        con.execute(
            "INSERT INTO forensic_flags (forensic_run_id, test, period, source, voucher_no, "
            "ledger, reason, over_threshold, flag_key) VALUES (?, 'je_unusual_pair', 'FY25', ?, "
            "?, ?, ?, true, ?) RETURNING flag_id",
            [
                run_id,
                f.source,
                f.voucher_no,
                f.ledger,
                f.reason,
                flag_key("je_unusual_pair", "FY25", f),
            ],
        ).fetchone()[0]
        for f in flags
    ]


def pair(credit: str) -> Flag:
    return Flag(1, "LV", 236, "lv.xlsx LV!236", "only voucher", Decimal(100000), "Misc Asset",
                "Journal", "UP2", key=("lv.xlsx", "LV", 236, "fixed_assets", credit))  # fmt: skip


def test_fo8_a_query_on_one_pair_is_not_a_query_on_the_other(
    con: duckdb.DuckDBPyConnection,
) -> None:
    ids = store(con, [pair("Hosting"), pair("Vendor X")])
    con.execute("INSERT INTO forensic_flag_queries VALUES (1, ?)", [ids[0]])

    linked = con.execute(
        "SELECT f.flag_id, (SELECT max(query_id) FROM (" + LINKS + ")) "
        "FROM forensic_flags f JOIN forensic_runs r USING (forensic_run_id) ORDER BY f.flag_id"
    ).fetchall()

    assert linked == [(ids[0], 1), (ids[1], None)]


def test_fo16_a_finding_moves_to_the_same_flag_of_the_new_run(
    con: duckdb.DuckDBPyConnection,
) -> None:
    old = store(con, [pair("Hosting"), pair("Vendor X")])
    for flag_id in old:
        con.execute("INSERT INTO fdd_finding_flags VALUES (7, ?)", [flag_id])
    new = store(con, [pair("Hosting")])
    (run_id,) = con.execute("SELECT max(forensic_run_id) FROM forensic_runs").fetchone()

    carry_findings(con, run_id, 1)

    links = con.execute("SELECT flag_id FROM fdd_finding_flags ORDER BY flag_id").fetchall()
    assert links == [(old[1],), (new[0],)]


def test_fo16_a_finding_on_a_flag_no_longer_given_says_so() -> None:
    line = finding_flags.superseded({"superseded_flag_ids": [83, 84]})

    assert line == (
        "forensic flags #83, #84 are no longer given by the latest run of their test: the "
        "evidence changed (`fin forensic flags`)"
    )
    assert finding_flags.superseded({"superseded_flag_ids": None}) is None


def test_fo17_a_finding_may_not_cite_a_stale_flag(con: duckdb.DuckDBPyConnection) -> None:
    [flag_id] = store(con, [pair("Hosting")], input_hash="before")
    current: Callable[[], dict[str, str]] = lambda: {"je_unusual_pair": "after"}  # noqa: E731

    found = finding_flags.problems(con, 1, "forensic", [flag_id], current=current)
    fresh = finding_flags.problems(
        con, 1, "forensic", [flag_id], current=lambda: {"je_unusual_pair": "before"}
    )

    assert found == [
        f"forensic flags #{flag_id} are in a stale run (a file, mapping or setting changed since): "
        "run `fin forensic run` and take the ids from `fin forensic flags`"
    ]
    assert fresh == []


def test_fo4_a_setting_for_an_unknown_company_is_refused(tmp_path: Path) -> None:
    write_default_config(tmp_path)
    before = config_path(tmp_path).read_text(encoding="utf-8")

    with pytest.raises(ForensicSettingInvalid) as raised:
        settings.set_value(Run("t", {}, tmp_path), tmp_path, "nosuchco", "gap_days", "5", USER)

    assert raised.value.code == "E990"
    assert config_path(tmp_path).read_text(encoding="utf-8") == before


def test_fo5_status_columns_line_up() -> None:
    rows = [
        {"test": "je_round", "period": "FY25", "text": "ran"},
        {"test": "bank_period_end_credit", "period": "FY26-YTD-SEP", "text": "not run"},
    ]

    assert status_lines(rows) == [
        "je_round                FY25          ran",
        "bank_period_end_credit  FY26-YTD-SEP  not run",
    ]


def test_fo6_a_number_typed_with_an_exponent_is_shown_in_digits(tmp_path: Path) -> None:
    write_default_config(tmp_path)
    ensure_database(company_db_path(tmp_path, "acme"), "company")

    done = settings.set_value(Run("t", {}, tmp_path), tmp_path, "acme", "round_unit", "1e3", USER)

    assert done["value"] == "1000"
    assert settings.show(Decimal("0.020")) == "0.020"
    assert settings.show((Decimal("5E+5"), Decimal("1000000"))) == "500000, 1000000"


ACCOUNT = "004105067890"


def masked(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(
        "INSERT INTO mask_values (token, kind, real_value, match_key, run_id) VALUES "
        "('ACCT-0002', 'bank_account', ?, ?, 'r')",
        [ACCOUNT, ACCOUNT],
    )


def test_fo18_an_account_number_in_a_file_name_is_its_token(con: duckdb.DuckDBPyConnection) -> None:
    masked(con)
    mask = account_masker(con)
    data = {
        "rows": [{"source": f"icici_{ACCOUNT}_fy25_q4.xlsx Statement!34", "amount": Decimal(1)}]
    }

    assert mask_tree(data, mask) == {
        "rows": [{"source": "icici_ACCT-0002_fy25_q4.xlsx Statement!34", "amount": Decimal(1)}]
    }
    assert mask(f"x{ACCOUNT}9.xlsx") == f"x{ACCOUNT}9.xlsx"


def test_fo18_the_query_export_keeps_the_token_in_a_file_name(
    con: duckdb.DuckDBPyConnection,
) -> None:
    masked(con)
    u = Unmasker(con)

    assert u.source("icici_ACCT-0002_fy25_q4.xlsx Statement!34; ACCT-0002") == (
        "icici_ACCT-0002_fy25_q4.xlsx Statement!34; ACCT-0002"
    )
    assert u("transfer to ACCT-0002") == f"transfer to {ACCOUNT}"


def test_fo18_fin_export_shows_a_bank_file_name_with_its_token(tmp_path: Path) -> None:
    write_default_config(tmp_path)
    ensure_database(audit_db_path(tmp_path), "audit")
    make_root(tmp_path)
    path = company_db_path(tmp_path, "acme")
    ensure_database(path, "company")
    with connect(path, write=True) as connection:
        masked(connection)
        connection.execute(
            "INSERT INTO findings (file_name, check_name, finding, status, run_id, recorded_at, "
            "status_run_id, status_at) VALUES (?, 'bank_tie', 'bank_statement_does_not_tie', "
            "'open', 'r', now(), 'r', now())",
            [f"icici_{ACCOUNT}_fy25_q4.xlsx"],
        )

    refresh_analytics(Run("t", {}, tmp_path))

    with connect(analytics_db_path(tmp_path)) as connection:
        names = connection.execute("SELECT file_name FROM findings").fetchall()
    assert names == [("icici_ACCT-0002_fy25_q4.xlsx",)]

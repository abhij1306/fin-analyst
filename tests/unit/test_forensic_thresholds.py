"""Forensic thresholds exactly at and either side of each edge (docs/forensic.md; the near-miss rule
in each family's docstring): a row that would flag but for a threshold it misses by less than 20% is
counted just outside, and two date gaps on one statement are two flags a query can tell apart."""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from fin.db.conn import connect
from fin.db.schema import ensure_database
from fin.forensic import settings
from fin.forensic.bank import Bank, BankLine, Statement
from fin.forensic.books import Books, Context, Line
from fin.forensic.families.bank_flows import bank_own_transfer, bank_round_trip
from fin.forensic.families.bank_rows import bank_date_gap
from fin.forensic.families.journal_lines import (
    je_period_end,
    je_reversed,
    je_sensitive,
    je_under_limit,
)
from fin.forensic.families.journal_vouchers import je_gap
from fin.forensic.run import flag_key
from fin.forensic.status import LINKS

FY24 = (date(2023, 4, 1), date(2024, 3, 31))
FY25 = (date(2024, 4, 1), date(2025, 3, 31))
FY26 = (date(2025, 4, 1), date(2026, 3, 31))
ZERO = Decimal(0)
THRESHOLD = Decimal(100000)
START, END = FY25


def values(**changed: object) -> dict[str, object]:
    return {**settings.values({}, "acme"), **changed}


def jline(row: int, ledger: str, day: date, debit: int = 0, credit: int = 0, **kw: object) -> Line:
    return Line(
        int(kw.get("file_id", 2)), "lv.xlsx", "LV", row, ledger, day, "Journal",
        str(kw.get("number", "JV/1")), Decimal(debit), Decimal(credit),
    )  # fmt: skip


def journal(lines: dict[str, list[Line]], period: str = "FY25", **changed: object) -> Context:
    files = {
        "FY24": (1, "a.xlsx", *FY24),
        "FY25": (2, "b.xlsx", *FY25),
        "FY26": (3, "c.xlsx", *FY26),
    }
    books = Books(list(files), files, {p: lines.get(p, []) for p in files}, {}, {}, "h")
    return Context(books, period, values(**changed), THRESHOLD, 90)


def bline(row: int, day: date, debit: int = 1000, credit: int = 0, **kw: object) -> BankLine:
    return BankLine(
        int(kw.get("file_id", 1)), str(kw.get("file_name", "s.xlsx")), "Statement", None, row,
        str(kw.get("account", "ACCT-0001")), day, str(kw.get("remarks", "NEFT")), "",
        Decimal(debit), Decimal(credit), None, None,
    )  # fmt: skip


def bank_ctx(rows: list[Statement], **changed: object) -> Context:
    bank = Bank(rows, {"FY25": FY25})
    books = Books(["FY25"], {}, {}, {}, {}, "h", {"FY25": {"bank"}}, bank=bank, bank_hash="b")
    return Context(books, "FY25", values(**changed), THRESHOLD, 90)


def statement(rows: tuple[BankLine, ...], **kw: object) -> Statement:
    start, end = kw.get("start", START), kw.get("end", END)
    account = rows[0].account if rows else "ACCT-0001"
    return Statement(1, "s.xlsx", "FY25", account, start, end, ZERO, rows)  # type: ignore[arg-type]


def gap(days: int):
    start = date(2024, 4, 1)
    end = start + timedelta(days=days + 1)
    return bank_date_gap(
        bank_ctx([statement((bline(2, start), bline(3, end)), start=start, end=end)])
    )


def test_thirty_two_days_with_no_line_is_a_flag_and_thirty_one_is_just_outside() -> None:
    flagged = gap(32)
    [flag] = flagged.flags
    assert flag.amount is None
    assert "32 days" in flag.reason
    assert flagged.near_misses == 0
    quiet = gap(31)
    assert quiet.flags == []
    assert quiet.near_misses == 1


def test_twenty_five_days_with_no_line_is_just_outside_and_twenty_four_is_not() -> None:
    assert gap(25).flags == []
    assert gap(25).near_misses == 1
    assert gap(24).flags == []
    assert gap(24).near_misses == 0


def two_gaps():
    start, mid, end = date(2024, 4, 1), date(2024, 6, 3), date(2024, 8, 5)
    rows = (bline(2, start), bline(3, mid), bline(4, end))
    return bank_date_gap(bank_ctx([statement(rows, start=start, end=end)]))


def test_two_gaps_on_one_statement_name_different_stretches() -> None:
    flags = two_gaps().flags

    assert len(flags) == 2
    assert flags[0].source != flags[1].source
    assert "02-Apr-2024" in flags[0].source
    assert "02-Jun-2024" in flags[0].source
    assert "04-Jun-2024" in flags[1].source
    assert "04-Aug-2024" in flags[1].source
    assert all(f.amount is None for f in flags)


def test_a_query_on_one_date_gap_is_not_a_query_on_the_other(tmp_path: Path) -> None:
    flags = two_gaps().flags
    path = tmp_path / "co.duckdb"
    ensure_database(path, "company")
    with connect(path, write=True) as con:
        run_id = con.execute(
            "INSERT INTO forensic_runs (engagement_id, test, period, outcome, settings, flagged, "
            "over_threshold, near_misses, input_hash, run_id, created_at) VALUES (1, "
            "'bank_date_gap', 'FY25', 'ran', '{}', 2, 2, 0, 'h', 'r', now()) "
            "RETURNING forensic_run_id"
        ).fetchone()[0]
        ids = []
        for flag in flags:
            ids.append(
                con.execute(
                    "INSERT INTO forensic_flags (forensic_run_id, test, period, file_id, sheet, "
                    "source, entry_date, account, reason, over_threshold, flag_key) VALUES (?, "
                    "'bank_date_gap', 'FY25', ?, ?, ?, ?, ?, ?, true, ?) RETURNING flag_id",
                    [
                        run_id, flag.file_id, flag.sheet, flag.source, flag.entry_date,
                        flag.account, flag.reason, flag_key("bank_date_gap", "FY25", flag),
                    ],
                ).fetchone()[0]
            )  # fmt: skip
        con.execute("INSERT INTO forensic_flag_queries VALUES (9, ?)", [ids[0]])
        linked = con.execute(
            "SELECT f.flag_id, (SELECT max(query_id) FROM (" + LINKS + ")) "
            "FROM forensic_flags f JOIN forensic_runs r USING (forensic_run_id) ORDER BY f.flag_id"
        ).fetchall()

    assert linked == [(ids[0], 9), (ids[1], None)]


def test_one_rupee_either_side_of_the_query_threshold() -> None:
    lines = [
        jline(2, "cash", date(2024, 6, 3), debit=100000, number="JV/100"),
        jline(3, "cash", date(2024, 6, 4), debit=99999, number="JV/99"),
        jline(4, "cash", date(2024, 6, 5), debit=80000, number="JV/80"),
        jline(5, "cash", date(2024, 6, 6), debit=79999, number="JV/79"),
    ]

    outcome = je_sensitive(journal({"FY25": lines}))

    assert [f.voucher_no for f in outcome.flags] == ["JV/100"]
    assert outcome.near_misses == 2


def test_the_last_five_days_start_on_the_day_after_the_window_opens() -> None:
    lines = [
        jline(2, "Accrual", date(2025, 3, 27), debit=100000, number="JV/27"),
        jline(3, "Accrual", date(2025, 3, 26), debit=100000, number="JV/26"),
        jline(4, "Accrual", date(2025, 3, 25), debit=100000, number="JV/25"),
    ]

    outcome = je_period_end(journal({"FY25": lines}))

    assert [f.voucher_no for f in outcome.flags] == ["JV/27"]
    assert outcome.near_misses == 1


def test_a_period_end_journal_one_rupee_under_the_threshold_is_just_outside() -> None:
    just = jline(2, "Accrual", date(2025, 3, 31), debit=99999, number="JV/99")
    below = jline(3, "Other", date(2025, 3, 31), debit=79999, number="JV/79")

    just_out = je_period_end(journal({"FY25": [just]}))
    neither = je_period_end(journal({"FY25": [below]}))

    assert just_out.flags == []
    assert just_out.near_misses == 1
    assert neither.flags == []
    assert neither.near_misses == 0


def test_a_reversal_on_the_fifteenth_day_is_a_flag_and_the_sixteenth_is_just_outside() -> None:
    journal_line = jline(2, "Accrued income", date(2025, 3, 31), debit=200000, number="JV/9")
    day_15 = jline(5, "Accrued income", date(2025, 4, 15), credit=200000, number="JV/15", file_id=3)
    day_16 = jline(6, "Accrued income", date(2025, 4, 16), credit=200000, number="JV/16", file_id=3)

    flagged = je_reversed(journal({"FY25": [journal_line], "FY26": [day_15]}))
    outside = je_reversed(journal({"FY25": [journal_line], "FY26": [day_16]}))

    assert [f.voucher_no for f in flagged.flags] == ["JV/9"]
    assert flagged.near_misses == 0
    assert outside.flags == []
    assert outside.near_misses == 1


def test_a_reversal_one_rupee_under_the_threshold_is_just_outside() -> None:
    journal_line = jline(2, "Accrued income", date(2025, 3, 31), debit=99999, number="JV/9")
    back = jline(5, "Accrued income", date(2025, 4, 1), credit=99999, number="JV/1", file_id=3)

    outcome = je_reversed(journal({"FY25": [journal_line], "FY26": [back]}))

    assert outcome.flags == []
    assert outcome.near_misses == 1


def test_an_amount_at_the_approval_limit_is_not_flagged_and_the_lower_bound_is() -> None:
    limit = (Decimal(500000),)
    at_limit = jline(2, "Rent", date(2024, 6, 3), debit=500000, number="JV/at")
    lower = jline(3, "Rent", date(2024, 6, 4), debit=490000, number="JV/low")
    under = jline(4, "Rent", date(2024, 6, 5), debit=489999, number="JV/under")

    at = je_under_limit(journal({"FY25": [at_limit]}, approval_limits=limit))
    on_bound = je_under_limit(journal({"FY25": [lower]}, approval_limits=limit))
    outside = je_under_limit(journal({"FY25": [under]}, approval_limits=limit))

    assert at.flags == []
    assert at.near_misses == 0
    assert [f.voucher_no for f in on_bound.flags] == ["JV/low"]
    assert outside.flags == []
    assert outside.near_misses == 1


def test_an_amount_in_the_band_but_under_the_query_threshold_is_just_outside() -> None:
    line = jline(2, "Rent", date(2024, 6, 3), debit=98000, number="JV/98")

    outcome = je_under_limit(journal({"FY25": [line]}, approval_limits=(Decimal(100000),)))

    assert outcome.flags == []
    assert outcome.near_misses == 1


def series(present: list[int]):
    lines = [
        Line(
            1,
            "lv.xlsx",
            "LV",
            n,
            "Rent",
            date(2024, 6, 1),
            "Journal",
            f"JV/{n}",
            Decimal(1000),
            ZERO,
        )
        for n in present
    ]
    books = Books(["FY25"], {"FY25": (1, "lv.xlsx", *FY25)}, {"FY25": lines}, {}, {}, "h")
    return je_gap(Context(books, "FY25", values(), THRESHOLD, 90))


def test_a_series_of_the_minimum_with_a_gap_is_flagged_and_without_one_is_not() -> None:
    missing = series([n for n in range(1, 22) if n != 9])
    whole = series(list(range(1, 21)))

    assert missing.outcome == "ran"
    assert [f.voucher_no for f in missing.flags] == ["JV/9"]
    assert missing.flags[0].amount is None
    assert whole.outcome == "ran"
    assert whole.flags == []
    assert whole.near_misses == 0


def test_a_series_just_short_of_the_minimum_with_a_gap_is_just_outside() -> None:
    short = series([n for n in range(1, 21) if n != 9])
    at_band = series([n for n in range(1, 18) if n != 8])
    below = series([n for n in range(1, 17) if n != 8])

    assert short.outcome == "too_few"
    assert short.population == 19
    assert short.flags == []
    assert short.near_misses == 1
    assert at_band.outcome == "too_few"
    assert at_band.near_misses == 1
    assert at_band.flags == []
    assert below.outcome == "too_few"
    assert below.near_misses == 0
    assert below.flags == []


def test_seven_days_out_and_back_is_a_round_trip_and_eight_is_just_outside() -> None:
    out = bline(2, date(2024, 4, 1), debit=200000)
    back_7 = bline(3, date(2024, 4, 8), debit=0, credit=200000)
    back_8 = bline(3, date(2024, 4, 9), debit=0, credit=200000)

    flagged = bank_round_trip(bank_ctx([statement((out, back_7))]))
    outside = bank_round_trip(bank_ctx([statement((out, back_8))]))

    assert len(flagged.flags) == 1
    assert flagged.near_misses == 0
    assert outside.flags == []
    assert outside.near_misses == 1


def test_an_own_account_line_three_days_away_is_not_flagged_and_four_is_just_outside() -> None:
    def moved(day: date):
        here = bline(2, date(2024, 4, 10), debit=200000, remarks="TRF TO ACCT-0002")
        there = bline(
            3, day, debit=0, credit=200000, file_id=2, account="ACCT-0002", file_name="t.xlsx"
        )
        other = Statement(2, "t.xlsx", "FY25", "ACCT-0002", START, END, ZERO, (there,))
        return bank_own_transfer(bank_ctx([statement((here,)), other]))

    inside = moved(date(2024, 4, 13))
    outside = moved(date(2024, 4, 14))

    assert inside.flags == []
    assert inside.near_misses == 0
    assert outside.flags == []
    assert outside.near_misses == 1

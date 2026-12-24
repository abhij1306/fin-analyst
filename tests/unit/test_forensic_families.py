"""SPEC-18 PR 1 on synthetic books: the tests the mock does not reach (a Benford group that does
not conform, a gap in a long series, too few entries, a test that cannot run), and the tests'
thresholds as playbook rules: a value is parsed by its rule and a bad one refused with E710."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from fin.audit.errors import PlaybookEntryInvalid
from fin.forensic import registry
from fin.forensic.books import Asset, Books, Context, Invoice, Line
from fin.forensic.families.counterparty import cp_capitalised, cp_loan_no_trade
from fin.forensic.families.journal_vouchers import BENFORD, je_benford, je_gap
from fin.forensic.run import _outcome
from fin.playbook.rules import parse_value
from tests.helpers import FORENSIC_DEFAULTS

START, END = date(2024, 4, 1), date(2025, 3, 31)


def line(n: int, amount: Decimal, ledger: str = "Rent", number: str | None = None) -> Line:
    day = START + timedelta(days=n % 300)
    return Line(1, "lv.xlsx", "Sheet1", n + 2, ledger, day, "Journal", number, amount, Decimal(0))


def books(lines: list[Line], loaded: set[str] | None = None) -> Books:
    return Books(
        periods=["FY25"],
        files={"FY25": (1, "lv.xlsx", START, END)},
        lines={"FY25": lines},
        groups={"FY25": {"Rent": "Indirect Expenses"}},
        accounts={},
        data_hash="h",
        loaded={"FY25": loaded or {"ledger_vouchers", "trial_balance"}},
    )


def context(lines: list[Line], **changed: object) -> Context:
    values = {**FORENSIC_DEFAULTS, **changed}
    return Context(books(lines), "FY25", values, Decimal(100000), 90)


def benford_lines(count: int) -> list[Line]:
    """`count` amounts whose first digits follow Benford's law."""
    out: list[Line] = []
    for digit, share in BENFORD.items():
        out += [line(len(out), Decimal(digit * 100 + 7)) for _ in range(round(count * share))]
    return out


def test_benford_flags_a_group_that_does_not_conform() -> None:
    nines = [line(n, Decimal(950 + n % 40)) for n in range(1000)]
    outcome = je_benford(context(nines))

    assert outcome.outcome == "ran"
    assert outcome.population == 1000
    [flag] = outcome.flags
    assert "in Indirect Expenses (deviation" in flag.reason
    assert "first digit 9 on 100.0% of 1000 lines" in flag.reason


def test_benford_is_one_flag_however_many_groups_do_not_conform() -> None:
    nines = [line(n, Decimal(950 + n % 40)) for n in range(1000)]
    eights = [line(n, Decimal(850 + n % 40), "Hosting") for n in range(1000)]
    ctx = context([*nines, *eights])
    ctx.books.groups["FY25"]["Hosting"] = "Direct Expenses"

    [flag] = je_benford(ctx).flags
    assert "Indirect Expenses" in flag.reason
    assert "Direct Expenses" in flag.reason


def test_an_accrued_incentive_or_a_tax_balance_is_not_a_loan() -> None:
    rows = [
        ("Export Incentives Receivable", 900000, 0, "JV/1"),
        ("Export Incentives", 0, 900000, "JV/1"),
        ("TDS Receivable", 900000, 0, "JV/2"),
        ("Bank", 0, 900000, "JV/2"),
        ("Loan to Sable Traders", 900000, 0, "JV/3"),
        ("Bank", 0, 900000, "JV/3"),
        ("Loan to Alder Mills", 900000, 0, "JV/4"),
    ]
    lines = [
        Line(
            1, "lv.xlsx", "S", n, ledger, START, "Journal", number, Decimal(debit), Decimal(credit)
        )
        for n, (ledger, debit, credit, number) in enumerate(rows, 2)
    ]
    ctx = context(lines)
    ctx.books.accounts.update(
        {"Export Incentives Receivable": "loans_current", "Export Incentives": "other_income",
         "TDS Receivable": "loans_current", "Loan to Sable Traders": "loans_current",
         "Loan to Alder Mills": "loans_current",
         "Bank": "cash_and_bank_balances"}
    )  # fmt: skip
    invoice = Invoice(2, "r.xlsx", "S", 2, "sales", "CUST-0001", "I/1", START, Decimal(1))
    ctx.books.invoices["FY25"] = [invoice]

    assert [f.ledger for f in cp_loan_no_trade(ctx).flags] == [
        "Loan to Sable Traders",
        "Loan to Alder Mills",
    ]


@pytest.mark.parametrize(
    ("description", "flagged"),
    [
        ("Overhauling and re-lining of furnace 2", True),
        ("Roof sheet replacement and leak repair", True),
        ("Repainting and floor repair", True),
        ("Annual shutdown maintenance - refractory", True),
        ("Spindle reconditioning", True),
        ("Refurbishment of canteen", True),
        ("CNC turning centre", False),
        ("Pipeline inspection rig", False),
    ],
)
def test_a_repair_added_to_the_asset_register_is_flagged(description: str, flagged: bool) -> None:
    ctx = context([])
    asset = Asset(3, "far.xlsx", "FAR", 9, "FA-1", description, "Plant", Decimal(900000))
    ctx.books.assets["FY25"], ctx.books.loaded["FY25"] = [asset], {"fixed_assets"}

    outcome = cp_capitalised(ctx)

    assert [f.source for f in outcome.flags] == (["far.xlsx FAR!9"] if flagged else [])
    assert outcome.population == 1


def test_two_repairs_on_one_asset_are_two_flags_and_a_register_with_none_has_run() -> None:
    ctx = context([])
    del ctx.books.files["FY25"]
    assert cp_capitalised(ctx).outcome == "cannot_run"
    ctx.books.loaded["FY25"] = {"fixed_assets"}
    assert cp_capitalised(ctx).outcome == "ran"
    ctx.books.assets["FY25"] = [
        Asset(3, "far.xlsx", "FAR", row, "FA-1", "Roof repair", "Plant", Decimal(900000))
        for row in (9, 10)
    ]
    assert len({f.key for f in cp_capitalised(ctx).flags}) == 2


def test_benford_passes_a_conforming_group_and_counts_too_few() -> None:
    assert je_benford(context(benford_lines(1000))).flags == []
    few = je_benford(context(benford_lines(400)))
    assert (few.outcome, few.minimum) == ("too_few", 1000)


def test_a_gap_in_a_long_series_is_flagged_once() -> None:
    lines = [line(n, Decimal(1000), number=f"JV/{n:03d}") for n in range(1, 31) if n != 17]
    outcome = je_gap(context(lines))

    assert [f.voucher_no for f in outcome.flags] == ["JV/017"]
    assert outcome.flags[0].amount is None
    assert je_gap(context(lines[:10])).outcome == "too_few"


def test_a_test_cannot_run_without_its_input_or_its_files() -> None:
    ctx = context([line(1, Decimal(495000))])
    limit = _outcome(registry.tests()["je_under_limit"], ctx, ctx.books)
    assert limit.outcome == "cannot_run"
    assert "approval_limits" in (limit.needs or "")

    only = books([line(1, Decimal(10))], {"ledger_vouchers"})
    benford = _outcome(
        registry.tests()["je_benford"], Context(only, "FY25", ctx.settings, Decimal(1), 90), only
    )
    assert benford.outcome == "cannot_run"
    assert "trial balance" in (benford.needs or "")


@pytest.mark.parametrize(
    ("rule", "text", "value"),
    [
        ("period_end_days", "3", 3),
        ("holidays", "08-15, 2025-01-26", ("08-15", "2025-01-26")),
        ("round_unit", "1e3", Decimal(1000)),
        ("min_amount", "query_threshold", "query_threshold"),
    ],
)
def test_a_forensic_threshold_is_a_playbook_rule(rule: str, text: str, value: object) -> None:
    assert parse_value(rule, text) == value


@pytest.mark.parametrize(
    ("rule", "text"),
    [
        ("period_end_days", "two"),
        ("limit_band", "1.5"),
        ("weekend_days", "Funday"),
        ("round_unit", "-5"),
    ],
)
def test_a_bad_forensic_value_is_refused(rule: str, text: str) -> None:
    with pytest.raises(PlaybookEntryInvalid) as raised:
        parse_value(rule, text)

    assert raised.value.code == "E710"

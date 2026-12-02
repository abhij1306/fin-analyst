"""The playbook rules of the forensic tests (`fin.playbook.rules` holds them all): each test's
thresholds and the inputs the user states, with fin's default and why (docs/decisions/README.md,
"Forensic tests"). The value a run uses is the company's engagement's entry, else the entry for
every company, else the default; a test that needs a rule with no value (`approval_limits`) cannot
run until the user sets it. `min_amount` and `near_miss` are shared by every test."""

from decimal import Decimal

from fin.playbook.rule_kinds import (
    THRESHOLD,
    Rule,
    at_least,
    dates,
    labels,
    limits,
    positive,
    rupees_or_threshold,
    share,
    weekdays,
)

FAMILIES = "forensic/families/"
WHOLE = "a whole number, at least 1"
NUMBER = "a number above 0"
SHARE = "a fraction above 0 and below 1"
LABELS = "words, comma-separated"


FORENSIC_RULES = (
    Rule(
        "min_amount",
        "rupees above 0, or query_threshold",
        rupees_or_threshold,
        THRESHOLD,
        "single-entry tests flag only amounts at or above this (default: the engagement's query "
        "threshold), so a test does not flood a real ledger",
        ("forensic/books.py",),
    ),
    Rule(
        "near_miss",
        SHARE,
        share,
        Decimal("0.8"),
        "a near miss is at or above this share of a threshold without reaching it: within a fifth",
        ("forensic/books.py",),
    ),
    Rule(
        "flow_days",
        WHOLE,
        at_least(1),
        7,
        "money out and the same amount back on one account within a week",
        (FAMILIES + "bank_flows.py",),
    ),
    Rule(
        "cash_words",
        LABELS,
        labels,
        ("CASH DEP", "CASH DEPOSIT", "CASH WDL", "CASH WITHDRAWAL", "BY CASH", "ATM", "SELF"),
        "the words Indian bank statements print on cash deposits and withdrawals, short and "
        "spelled out (a word matches whole: SELF-HELP is not SELF); add the company's bank's own",
        (FAMILIES + "bank_flows.py",),
    ),
    Rule(
        "gap_days",
        WHOLE,
        at_least(1),
        31,
        "a month with no transaction inside a statement's period; an operating account moves "
        "money every month",
        (FAMILIES + "bank_rows.py",),
    ),
    Rule(
        "new_vendor_share",
        SHARE,
        share,
        Decimal("0.1"),
        "a new vendor with a tenth or more of the period's purchases",
        (FAMILIES + "counterparty.py",),
    ),
    Rule(
        "spike_factor",
        NUMBER,
        positive,
        Decimal(3),
        "a month at three times the vendor's median",
        (FAMILIES + "counterparty.py",),
    ),
    Rule(
        "spike_history",
        WHOLE,
        at_least(1),
        6,
        "the vendor's median needs six earlier months with purchases",
        (FAMILIES + "counterparty.py",),
    ),
    Rule(
        "credit_note_types",
        LABELS,
        labels,
        ("Credit Note",),
        "Tally's credit note voucher type; add the company's own names",
        (FAMILIES + "counterparty.py",),
    ),
    Rule(
        "journal_types",
        LABELS,
        labels,
        ("Journal",),
        "manual entries; sales, payments and receipts are dated by invoices and the bank",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "round_unit",
        NUMBER,
        positive,
        Decimal(1_000_000),
        "multiples of 1,000 and 1,00,000 are routine (rent, hosting, retainers)",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "weekend_days",
        "weekday names, comma-separated",
        weekdays,
        ("Sunday",),
        "many Indian companies work on Saturdays",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "holidays",
        "dates as MM-DD (every year) or YYYY-MM-DD, comma-separated",
        dates,
        ("01-26", "08-15", "10-02"),
        "the national holidays with fixed dates, every year (MM-DD); add the company's own, or a "
        "single date as YYYY-MM-DD",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "period_end_days",
        WHOLE,
        at_least(1),
        5,
        "the last days of a period",
        (FAMILIES + "journal_lines.py", "forensic/measures.py"),
    ),
    Rule(
        "reversal_days",
        WHOLE,
        at_least(1),
        15,
        "the first days of the next period",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "limit_band",
        SHARE,
        share,
        Decimal("0.02"),
        "within 2% below a limit the user states",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "approval_limits",
        "rupee amounts above 0, comma-separated",
        limits,
        None,
        "the company's approval limits, as the user states them; none is assumed",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "sensitive_accounts",
        LABELS,
        labels,
        ("revenue", "cash", "trade_receivables", "trade_payables"),
        "the accounts a journal should rarely touch: revenue, cash and bank, receivables and "
        "payables",
        (FAMILIES + "journal_lines.py",),
    ),
    Rule(
        "min_series",
        WHOLE,
        at_least(1),
        20,
        "a voucher series needs 20 numbers to show a gap",
        (FAMILIES + "journal_vouchers.py",),
    ),
    Rule(
        "rare_max_lines",
        WHOLE,
        at_least(1),
        2,
        "a rare ledger has at most this many lines, and no line in another loaded period",
        (FAMILIES + "journal_vouchers.py",),
    ),
    Rule(
        "min_population",
        WHOLE,
        at_least(1),
        500,
        "rare ledgers and unusual pairs need 500 lines in the period to mean anything",
        (FAMILIES + "journal_vouchers.py",),
    ),
    Rule(
        "benford_min_lines",
        WHOLE,
        at_least(1),
        1000,
        "published Benford work recommends 1,000 items or more per group",
        (FAMILIES + "journal_vouchers.py",),
    ),
    Rule(
        "benford_min_amount",
        NUMBER,
        positive,
        Decimal(10),
        "first digits of amounts of 10 rupees or more",
        (FAMILIES + "journal_vouchers.py",),
    ),
    Rule(
        "benford_mad",
        SHARE,
        share,
        Decimal("0.015"),
        "the published bound of nonconformity of the mean absolute deviation of first digits",
        (FAMILIES + "journal_vouchers.py",),
    ),
)
FORENSIC = tuple(rule.name for rule in FORENSIC_RULES)

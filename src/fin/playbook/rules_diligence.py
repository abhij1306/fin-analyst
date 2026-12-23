"""The playbook rules of diligence and the FDD (`fin.playbook.rules` holds them all): the query
threshold, the credit terms and the bank matching windows, the categories an adjustment may have,
the indicative gratuity's assumptions, the cut-off windows and the topics of management
inquiries."""

from decimal import Decimal

from fin.playbook.rule_kinds import Rule, account_ledgers, amount, fraction, names, paise, whole

ADJUSTMENT_CATEGORIES = ("management", "normalisation", "reclassification", "recast", "error")
INQUIRY_TOPICS = (
    "revenue_recognition", "cut_off", "mis_kpi", "accounting_policies", "capitalisation",
    "provisions", "related_parties", "tax", "contingencies", "other",
)  # fmt: skip
NAMES = "names in lower-case letters, digits and '_', comma-separated"
DAYS = "a whole number from 0 to 3650"
BANK = "reconcile/bank_lines.py"

DILIGENCE_RULES = (
    Rule(
        "query_threshold",
        "rupees of 0 or more, to the paisa (0: every difference)",
        paise,
        Decimal("100000.00"),
        "a difference, flag or sample line at or above this many rupees needs an accountant query",
        ("playbook/values.py", "db/schema/company.sql"),
    ),
    Rule(
        "invoice_due_days",
        DAYS,
        whole(0, 3650),
        90,
        "credit terms: an unmatched invoice is overdue after this many days (the client, "
        "2026-11-27: 90 days); bank_vs_invoices ages invoices and cp_credit_note reads it",
        (BANK, "diligence/gates.py", "forensic/run.py", "forensic/families/counterparty.py"),
    ),
    Rule(
        "match_window_days",
        DAYS,
        whole(0, 3650),
        60,
        "bank matching: a receipt matches an invoice when their dates are at most this many days "
        "apart (passes 2 and 3), never fewer than the credit terms (invoice_due_days)",
        (BANK,),
    ),
    Rule(
        "fx_window_days",
        DAYS,
        whole(0, 3650),
        7,
        "days between the bank and the books: bank_vs_ledger pairs a bank line with an entry, and "
        "a foreign-currency receipt takes its booked rupee value from a Ledger Vouchers receipt, "
        "at most this many days apart; a receipt taken back within them is not one",
        (BANK, "reconcile/bank_ledger.py"),
    ),
    Rule(
        "bank_ledgers",
        "account=ledger, the account as fin shows it (ACCT-0001), several separated by ';'",
        account_ledgers,
        None,
        "which bank ledger is an account's, where bank_vs_ledger cannot tell by their lines",
        ("reconcile/bank_ledger.py",),
    ),
    Rule(
        "adjustment_categories",
        NAMES,
        names,
        ADJUSTMENT_CATEGORIES,
        "the categories an adjustment may have",
        ("diligence/adjustments.py",),
    ),
    Rule(
        "gratuity_min_years",
        "a whole number from 0 to 50",
        whole(0, 50),
        5,
        "the indicative gratuity counts employees with at least this many years of service",
        ("diligence/provisions.py",),
    ),
    Rule(
        "gratuity_cap",
        "rupees of 0 or more",
        amount,
        Decimal("2000000.00"),
        "the indicative gratuity of one employee is capped at this",
        ("diligence/provisions.py",),
    ),
    Rule(
        "basic_share",
        "a fraction above 0 and at most 1",
        fraction,
        Decimal("0.5"),
        "the indicative gratuity's wages: gross salary times this (the payroll has no basic pay)",
        ("diligence/provisions.py",),
    ),
    Rule(
        "cutoff_days",
        DAYS,
        whole(0, 3650),
        15,
        "sales_cutoff: sales invoiced within this many days of a year end whose service is on the "
        "other side of it",
        ("reconcile/cutoff.py",),
    ),
    Rule(
        "unrecorded_days",
        DAYS,
        whole(0, 3650),
        60,
        "purchase_cutoff: purchases invoiced within this many days after a year end for a service "
        "that ended by it",
        ("reconcile/cutoff.py",),
    ),
    Rule(
        "inquiry_topics",
        NAMES,
        names,
        INQUIRY_TOPICS,
        "the topics a management inquiry may have",
        ("diligence/inquiries.py",),
    ),
)

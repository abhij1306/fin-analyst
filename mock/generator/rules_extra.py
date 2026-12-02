"""Its part of mock/EXPECTED.md: an engagement with 120-day credit terms and revenue recognised on
the invoice date (SPEC-23 row 4). No file of its own: the data room's documents, with both
recorded in the playbook for the engagement."""

from mock.generator import data_counterparty as cp

DUE_DAYS = 120
WORDS = "We book revenue when we invoice; customers get 120 days."
NOTHING = "recognised on invoice date (playbook P-001, the user's words, <date>): nothing to recast"


def section() -> list[str]:
    """What fin shows once the engagement has 120-day credit terms and revenue_timing is
    invoice_date."""
    when, note, _, _ = cp.CREDIT_NOTES[1]
    return [
        "## Credit terms of 120 days and revenue on invoice date (SPEC-23 row 4)",
        "",
        "Record the revenue timing with `fin playbook add --scope corvane --topic revenue --rule "
        'revenue_timing --value invoice_date --decision "Revenue on invoice date" --words '
        f'"{WORDS}"`, then the credit terms with `fin playbook add --scope corvane --topic '
        "customers --rule "
        f'invoice_due_days --value {DUE_DAYS} --decision "Credit terms of {DUE_DAYS} days" '
        f'--words "{WORDS}"`. Then:',
        "",
        f'- `fin recast run corvane` says, for each annual period, "{NOTHING}" and proposes no '
        "adjustment.",
        f'- `fin reconcile corvane sales_cutoff` lists one line, "{NOTHING}", and no invoice.',
        f"- `fin forensic run corvane`: cp_credit_note in FY24 flags C3's 31-Mar-2024 invoice, "
        f"credited by {note} on {when:%d-%b-%Y} (day 100 of FY25), within the engagement's "
        f"credit terms of {DUE_DAYS} days; at the default 90 days it is a near miss.",
        "- `fin playbook list corvane` lists revenue_timing = invoice_date (playbook P-001), "
        f"invoice_due_days = {DUE_DAYS} (playbook P-002) and every other rule at fin's default.",
        "",
    ]

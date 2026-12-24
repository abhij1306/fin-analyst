# Forensic tests

Part of a diligence engagement ([diligence.md](diligence.md)); commands in [commands.md](commands.md).

Tests over the Ledger Vouchers, bank statements and registers of the open engagement's periods. A flag is an entry for
the company to explain: it becomes a query the user approves; nothing is changed to clear it, and no test scores or
rates an entry (flags are only ordered by amount). The defaults and minimum populations are product readings in
[decisions/README.md](decisions/README.md).

- **Runs**: one per test and period, with outcome `ran`, `too_few` or `cannot_run`, the population and minimum, what it
  needs, the vouchers not whole, the settings used, the flagged, at-or-above-threshold and just-outside counts, and an
  input hash. Every run is kept; the latest per test and period is current. A run is **stale** when a loaded trial
  balance, Ledger Vouchers or register file, a confirmed ledger mapping, the threshold or a setting it reads changed
  since (a bank test: a loaded bank statement, the register parties, the threshold or a setting).
- **Flags**: source file and sheet!row, voucher, ledger, its confirmed account (or the ledger with "mapping not
  confirmed" in the reason), the party as its token, the amount (none for a gap, never 0) and the reason in words. A
  voucher with no number or no type is named so ("a Journal voucher with no number"). Each flag has an identity: its
  test, period and what it flags (a gap's series and first missing number, an account pair on a line, an account's
  month or stretch, a Benford digit; else its source row, voucher and ledger), never its wording.
- **Too few and cannot run**: below its minimum population a test reports too few entries with the count and minimum
  and flags nothing. Without a file it reads (the previous or next period, the next being the one starting the day
  after this one ends, never a later year; a trial balance) or an input the user keeps (`approval_limits`) it reports
  cannot run and what it needs.
- **What a run could not see**: a run that ran also names, in what it needs, the ledgers of the period with no
  confirmed mapping (how many, on how many lines: the test could not classify them), and, for a test reading
  `journal_types` or `credit_note_types`, that no voucher of the period (the next period for credit notes) is of a
  type named, listing the types found. Voucher types match in any case.

**Journal tests**: `je_round`, `je_weekend`, `je_period_end`, `je_reversed`, `je_sensitive` (single lines of
`journal_types` vouchers, amounts at or above `min_amount`, the threshold by default); `je_duplicate` (vouchers of
any type with the same ledger, date, side and amount; a voucher with no number is its own voucher) and
`je_under_limit` (lines of any type); `je_gap` (one flag per run of missing numbers in a series, naming the range and
count; a series with more numbers missing than present is too sparse to test and the run says so), `je_rare_ledger`, `je_unusual_pair` and `je_benford` (voucher series, ledgers, account pairs of vouchers
rebuilt from every ledger block, a line with no voucher number being its own voucher, and first digits per Tally
group, one flag per period naming the groups that deviate; each needs a minimum population).

**Bank tests**, on the lines of every loaded rupee bank statement, Excel or PDF (a statement in another currency is
left out and the period's state names it). A statement printed newest first (its first row dated after its last) is
read oldest first, its opening balance taken from the oldest row when the header gives none. A flag's account is the `ACCT-` token; remarks are not printed. Single-row
tests flag amounts at or above `min_amount` (a balance break: the difference). A case just outside an amount
threshold is a near miss when it is at least `near_miss` (shared setting, 0.8) of it.

- `bank_balance_chain`: a row whose balance is not the balance above (the opening for the first row) plus its credit
  less its debit, naming the balance expected. A row with no balance is not checked and the expected balance carries
  through it (the period's state names such rows); a dated row with no movement that prints a balance stays in the
  chain; a statement with no row balances cannot run.
- `bank_date_order` (a row dated before the row above), `bank_duplicate` (same date, side, amount, remarks ignoring
  case and surrounding spaces, and reference in one statement; owner, 2026-11-30), `bank_round` (an account's months with three or more multiples of `round_unit`), `bank_date_gap`
  (more than `gap_days` with no line inside a statement's period; no amount; the source names the stretch, so each gap
  is its own flag and query).
- `bank_round_trip`: money out and the same amount back, or in then out, on one account within `flow_days` (the first
  line; naming the party's token when both remarks name the same register party). A line whose remarks say interest is
  left out: a loan account debits its interest and is credited the same day.
- `bank_own_transfer`: remarks naming another of the company's accounts with no line of the same amount on the
  opposite side on it (a debit here, a credit there) within 3 days, where that account's statement covers the date
  (owner, 2026-11-30).
- `bank_period_end_credit`: a credit in the last `period_end_days` of a period debited again in the first
  `reversal_days` of the next; cannot run without the next period's statements; an account with no statement there
  starting by the period's first day is not checked and named.
- `bank_cash`: one flag per account and month whose lines with a `cash_words` word or phrase (whole words: "CASH
  DEPOSIT", "BY CASH", "SELF", not "SELF-HELP") add up to the threshold or more, with deposits, withdrawals and total.

**Counterparty tests** (without a register the register tests cannot run; a register flag's voucher is the invoice
number, its source the register row, its party the token, and it has no ledger):

- `cp_new_vendor`: a vendor with no invoice in an earlier loaded period and `new_vendor_share` of the period's
  purchases (one flag on its first invoice).
- `cp_vendor_spike`: a vendor's month at `spike_factor` times the median of its earlier months with purchases, with
  `spike_history` of them (flag on the month's largest invoice).
- `cp_under_limit`: purchase invoices within `limit_band` below an approval limit.
- `cp_credit_note`: a sales invoice in the last `period_end_days` of a period, then a `credit_note_types` voucher
  crediting the customer's ledger within the credit terms (the playbook rule `invoice_due_days`, 90 days by
  default) from the start of the next; the flag names the terms. Cannot run without the next period's Ledger
  Vouchers.
- `cp_setoff`: a journal debiting one party ledger and crediting another (a register party's ledger, or one mapped to
  trade receivables or payables).
- `cp_loan_no_trade`: a debit to a loans ledger whose name holds no party with an invoice in any loaded period; an accrual
  against income (an incentive receivable) and a tax, TDS or GST ledger are not loans.
- `cp_capitalised`: an addition in the fixed asset register whose description names a repair (overhaul, repair,
  refurbish, repaint, re-line, recondition, annual or shutdown maintenance), and a fixed-asset debit in a voucher whose credits are neither cash and bank nor a party.

**Measures** flag nothing: the metrics `accruals` and `accruals_to_assets` ([product.md](product.md#standard-statements-and-metrics)),
and period-end revenue (`period_end_revenue(days)`): per period, the sales register revenue invoiced in its last
calendar month and its last `period_end_days` days, each as a share of the period's revenue. `fin analytics` shows
them.

**Commands**:

- `fin forensic run` (E991 for an unknown test or a period not in the engagement). Each test and period is stored in
  its own transaction, so a test that fails keeps the runs stored before it. The run log has one line per test and
  period (outcome, counts, population), with no ledger or party name.
- `fin forensic status`: one line per test that ran (per period: flags, how many at or above the threshold, stale, too
  few entries), and the tests that cannot run or have not run grouped by reason; `--json` has each test and period. `fin forensic flags`: the latest runs' flags, those naming a disclosed related party first (as party,
  ledger, in the reason or in the bank remarks, by name or a director's surname, marked `related: <party>`), then the
  largest (a gap last), each with its source (an account number in a file name shown as its token), whether its run is stale and its
  query.
- **Settings**: the thresholds and the user's inputs (approval limits, holidays, weekend days, journal types,
  sensitive accounts, `gap_days`, `flow_days`, `cash_words`) are playbook rules ([product.md](product.md)): the
  company's engagement's entry, else the entry for every company, else fin's default. `fin playbook list` shows each
  with its value and source; `fin playbook add --scope <co> --rule <name> --value <value> --words "..."` states one
  on the user's words (a list is comma-separated; E710 for a bad value) and makes the runs it feeds stale. A test that
  needs a rule with no value (`approval_limits`) cannot run until the user states it. A number is shown in plain
  digits (`1e3` as 1000).
- **To a query**: `fin query raise <co> --flags 12,13 --question "..."` drafts one query for flags of a current run, of
  one period, at or above the threshold (a gap can go) and in no query that is not withdrawn (E992 for a flag unknown,
  superseded or stale; E993 for the rest). Its amount is the flags' amounts added without their signs; its sources
  are the flags'. The query stays on the flag with the same identity when the test runs again.
- `fin eval bundle` carries per test and period the latest outcome, settings, population, flagged and just-outside
  counts; no row, ledger or party.

## Saved checks

A check of the company's own that
the built-in tests do not cover, written by Claude as SQL over the loaded question views (`fin schema <co>`), and
proposed and confirmed like a saved metric. Its differences are queried, never fixed, and it is no gate input.

- **Flag check**: `fin check propose <co> <name> --sql <file> --definition "..." [--all]`. One read-only SELECT whose
  rows are flags: `period` (an engagement period), `description` (why the row is flagged), `source` (or `file_id`,
  from which fin writes "file sheet!row" or "file page N") and `amount` (exact, or NULL for none; 0 is refused);
  `ledger`, `account`, `party`, `voucher_type`, `voucher_no` and `entry_date` are kept when given.
- **Compare check**: `--left <file> --right <file> --key K --tolerance T`. Two SELECTs of `period`, the key column
  and an exact `amount`, one row per key and period; fin compares them into reconciliation lines (matched, a
  difference, only on one side). A difference within the tolerance (rupees) is matched with a note saying so.
- **Proposal**: fin runs the SQL once on a read-only connection with file access closed, through the `fin sql` guard
  (one SELECT; E810 for SQL naming `mask_values`), and stores the check `proposed` in `saved_checks` with its sha256
  and what it returned (the count, periods and first 20 rows or differing lines). `--all` stores it in the
  dictionary for every company, previewed on the company named. A name is used once in both places: a changed SQL is
  a new check under a new name. E720 refuses the rest and stores nothing.
- **Decision**: `fin check confirm|reject <co> <name>`, only when the user says. A rejected check stays with its run. A confirmed check is
  withdrawn the same way (`fin check withdraw <co> <name>`): it stops running and stays
  listed as `withdrawn` with who decided it, and its name stays taken. `fin check list|show`
  read them; `fin status` counts proposed checks.
- **Run**: a confirmed flag check runs in `fin forensic run` as test `check:<name>` for each engagement period into
  `forensic_flags` (its run is stale when its result changes); a confirmed compare check runs in `fin reconcile`
  (also `fin reconcile <co> check:<name>`) into `recon_runs`/`recon_items` and shows as a root on the Differences
  tree. A check that fails stops nothing else: the others run and are stored, then E721 names it and the next command
  (read it, or withdraw it and propose a new one under a new name). The plan in `fin status`
  lists the compare checks with the reconciliations and `fin forensic status` the flag checks with the tests.
- **To a query**: flag check flags with `fin query raise --flags`, compare check lines with `--items`, as for the built-in tests and reconciliations.
- The checks are no input of G1-G3: G2 reads the built-in reconciliations only. `fin sql --write` does not change
  `saved_checks` (E504).

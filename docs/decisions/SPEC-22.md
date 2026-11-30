# SPEC-22 readings

Readings the builder made where [SPEC-22](../specs/SPEC-22-playbook.md) left a detail open. They are readings, not
owner decisions: the owner can change any of them. Each names where to change it.

## Row 1: the decision playbook (2026-11-30)

- **A rejected proposal is kept as `rejected`** (reading): the spec lists `confirmed`, `proposed` and `withdrawn`;
  a proposal the user rejects was never in force, so it gets its own status and stays in the file with its words.
  Change it in `fin.playbook.store.STATUSES` and `fin.playbook.entries.decide`.
- **A company scope needs an open engagement** (reading): the spec's scope is "one engagement (`<company>` and its
  engagement id)"; `--scope <co>` takes the company's open engagement and is E710 when it has none. Change it in
  `fin.playbook.entries._scope`.
- **One confirmed entry per rule and scope** (reading): a second entry for a rule already set in the same scope is
  E710 unless it names the old one with `--replaces`, so the value in force is never ambiguous. Confirming a
  proposal that would clash is E711. Change it in `fin.playbook.entries.setting_same_rule`.
- **Withdrawing takes the user's words** (reading): as for adding, so a withdrawal records why. Change it in
  `fin.playbook.entries.withdraw`.
- **`rule()` takes the data folder** (reading): `fin.playbook.rule(root, company, name)`, as every fin function that
  reads the data folder does; the spec wrote `rule(company, name)`. Change it in `fin.playbook.resolve.rule`.
- **An unreadable playbook in `fin status`** (reading): `fin status` and Home show the E712 message in place of the
  proposed count, and the rest of the status still shows. Change it in `fin.status._playbook`.
- **A file changed while fin writes it is E712** (reading): fin checks the file's hash before it replaces it, so a
  hand edit made between reading and writing is never lost. Change it in `fin.playbook.store.save`.
- **`fin sources use` is row 2's** (reading): the spec's override for one source conflict belongs to the evidence class
  row (items 1 and 2); row 1 adds the rule only.

## Row 2: evidence classes, management figures and sources that disagree (2026-11-30)

- **`source_conflict = ask` holds the case in the outputs, not in the views** (reading): views cannot read
  playbook.toml, so `current_facts` always uses the user's choice, else the conservative figure; under `ask` every case
  not chosen is listed as "held for the user" with the figure used meanwhile. Change it in
  `fin.source_conflicts.reason` and `fin.claims.store.used`.
- **The conservative side comes from the chart of accounts** (reading): `higher` for an account under total equity and
  liabilities but not under equity, or one whose signs up the chain multiply to negative (expenses); `lower` otherwise
  (revenue, profit, assets, equity, cash flow). Kept in `account_sides`, refreshed wherever facts are written. Change
  it in `fin.map.dictionary.sides`.
- **The conservative pick comes before "the document whose own period it is"** (reading): two documents of the same
  standing that disagree are a conflict whether the figure is a document's own period or a later document's
  comparative column; the audited-over-provisional rule (decision 10) still comes first. Change the order in
  `current_facts` (db/schema/company_views.sql).
- **`fin sources use` takes the user's words** (reading): the spec says the override is "recorded with the user's
  words"; `--words` is required (E878). Choices are never deleted: an earlier one is marked replaced.
- **`claims_vs_books` is a table macro** (reading): `claims_vs_books(close_share := <claim_close_pct>)`, so the rule's
  value is passed in; a plain `FROM claims_vs_books()` in `fin sql` gives no `close` verdict, as when the rule is
  unset. A view would also slow every company database's creation. Change it in db/schema/claims.sql.
- **Revenue by class waits for row 3** (reading): the classes are item 4's; "later items add theirs". Add the measure to
  `fin.claims.MEASURES` and `books_measures` with row 3.
- **Headcount is the annual payroll's last snapshot** (reading): employees on the last snapshot of each period's loaded
  annual payroll file who had not left by then. Change it in `books_measures`.
- **Difference and share** (reading): difference = books minus the management figure, its share relative to the
  management figure; a share is stated as a fraction (0.42), a count as a whole number.
- **A claim's query** (reading): any stated claim can be queried (a figure with no books figure asks for its support);
  the amount is the difference without its sign for money, none for counts and shares; a claim in a query that is not
  withdrawn is refused (E876).
- **A finding's proposed class defaults to inference** (reading): `--class` takes inference or open, only for a finding
  with no amount link and no query; linked findings take their links' class.
- **Accepted adjustments keep reported EBITDA's class; "proposed, not applied" is inference** (reading): accepting is
  the user's decision on evidence, so adjusted EBITDA has the class of the figures under it. Change it in
  `fin.report.dd_tables.ebitda_table` and `fdd_finding_rows`.
- **Source choices are not separate gate inputs** (reading): gate G1 hashes every `current_facts` value, so a choice
  that changes the figure used reopens it. Change it in `fin.diligence.gate_inputs`.
- **A claim's words and source are stored as filed** (reading): like a stated figure's reason, not masked. Change it in
  `fin.diligence.mask_columns`.

## Row 6: hygiene checks, quality of earnings checks, fixed-asset register (2026-11-30)

- **A swapped date is flagged only when the swap brings it into the engagement** (reading): the day is 12 or less,
  differs from the month, the date as filed is outside the engagement and the swapped date is inside it. A date inside
  the engagement is never flagged, as fin cannot tell. Change it in `fin.diligence.hygiene.date_swaps`.
- **Books cut short compare the last voucher with the period end** (reading): more than `books_end_days` days before
  it is a finding naming the period's trial balance; a file with no voucher is one too. Change it in
  `fin.diligence.hygiene.cut_short`.
- **A trial balance with no profit and loss ledger** (reading): a ledger counts when it sits under a Tally profit and
  loss group or is confirmed to a profit and loss account. Change it in `fin.diligence.hygiene.PL_GROUPS`.
- **The register's accumulated depreciation is the closing balance** (reading), and closing cost is opening plus
  additions less disposals, NULL when any of them is blank. Change it in `templates/profiles/fixed_asset_register.toml`
  and `fdd_fixed_assets.sql`.
- **One-off income is one voucher of more than half its ledger's year** (reading), at or above the query threshold.
  Change it in `fdd_qoe_checks.sql` (`qoe_one_off_income`).
- **General expense names** (reading): sundry, sundries, miscellaneous, misc, other, others, general, as whole words,
  at or above the query threshold. Change it in `fdd_qoe_checks.sql` (`qoe_general_expenses`).
- **Stale receivables come from the latest `bank_vs_invoices` run** (reading): its open invoice lines at each year end;
  with no run the check says it is not known. Change it in `fdd_qoe_checks.sql` (`qoe_stale_receivables`).

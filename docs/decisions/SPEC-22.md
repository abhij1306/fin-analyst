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
- **`claims_vs_books()` is a table macro that reads the rule** (reading, audit fix 2026-12-01): it reads
  `claim_close_pct` from `rule_values` (macro `rule_value`), so `fin claims`, the databook and a plain
  `FROM claims_vs_books()` in `fin sql` give the same verdicts. A view would slow every company database's creation.
  Change it in db/schema/claims.sql.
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

## Row 3: revenue classes, the retention bases and the second revenue timing rule (2026-11-30)

- **`annual_slices` never recognises a slice before the line is billed** (reading): the first contract year goes in
  the month billed, each later year in the later of the month it starts and the month billed; a line of a year or less
  is one slice. Owner decision 8 names the rule, not the month. Change it in `fin.reconcile.timing.slices`.
- **The recast names the rule in its period line** (reading): the note "revenue_timing = <value> (<source>)" is part of
  the run's lines, so the input hash changes with the rule and an earlier run becomes stale; the output, the
  adjustment and the reports read it from there. Change it in `fin.reconcile.recast.compute`.
- **The status gate cache is not keyed on playbook changes** (reading): a rule change shows as stale on the next run of
  G3's checks, not on the cached status line. SPEC-23 row 4, which reads every rule, is the place to key it.
- **A gate context built without a data folder reads fin's default** (reading): there is no playbook to read. Change it
  in `fin.reconcile.timing.timing_of`.
- **Only the user marks a non-customer** (reading): "not a customer" is a decision on what a party is, like a sector;
  Claude cannot propose it (`--non-customer`, the Mappings screen). Confirming a sector makes the party a customer
  again. Non-customer lines form their own segment `non_customer` rather than disappearing, so revenue still adds up.
- **A proposed class counts, flagged provisional** (reading): in revenue by class and the recurring basis a proposed
  class is used and its revenue and lines are shown as provisional, as a proposed adjustment is shown "not applied";
  an unclassed product is `unmapped`, never guessed.
- **The size band is set by the previous year's revenue, else the current year's** (reading): a customer stays in one
  band for the year it is measured. Change it in `retention_bases` (db/schema/diligence_retention.sql).
- **Table macros read the rule values themselves** (reading, audit fix 2026-12-01): `retention_bases()`,
  `retention_bridge()`, `run_rate()` and `customer_profile()` read `size_bands` and `late_billing_months` from
  `rule_values` (macros `rule_bands`, `late_billing_months`), so plain SQL and the CLI give the same figures;
  `retention_by_basis` is `retention_bases()` and includes the size bands.
- **Contraction causes add up with a fifth line** (reading): product dropped, volume (quantity change at the prior
  average rate), price (the rest of a priced product's change) and unexplained (a product without a quantity), less
  "product added", so the causes always equal the contraction.
- **Returning means billed in a loaded year before the previous one** (reading): fin reads no register before the
  engagement, so a customer last billed before it is new.
- **Lost but billed late** (reading): a lost customer billed within `late_billing_months` after the year end is
  shown as such, with "settled" once the register's last invoice reaches that date; the customer stays lost.
- **Run-rate uses the register's contract dates** (reading): amount × 365 / contract days for recurring core lines
  whose contract covers the date; a recurring line without contract dates is counted and left out. With no product
  classed recurring there is no run-rate, only a note.
- **`revenue_by_class` is a claim measure** (reading): row 2 left it to this row; `--part` takes the class.
  The customer count leaves non-customers out.

For the client:

- Does the business bill multi-year contracts up front, and if so, which timing rule (service days or annual slices)
  does the team use?
- How long after a year end can an invoice for that year still arrive (`late_billing_months`, default 6)?
- Which customer size bands does the team use (`size_bands`, default 10 lakh, 1 crore, 5 crore)?

## Row 4: purchase-to-sale matching, named margins and half-year growth (2026-12-01)

- **Core lines only** (reading): `sales_vs_purchases` matches the `core` segment, as the spec says; pass-through
  lines keep their own link to the OEM purchase (`passthrough_lines`) and non-customer lines are not sales. A
  purchase whose Purchase Id is also on a pass-through line is still shared over every sales line that carries it.
  Change it in `fin.reconcile.sales_purchases.SEGMENT`.
- **Own services are the classes that resell nothing** (reading): `recurring`, `own_service`, `one_time` and
  `incentive` expect no purchase; only `resale` and `hardware` lines with no purchase are listed per invoice for a
  query; a product with no class is shown as not known. Change it in `fin.reconcile.sales_purchases.OWN` and
  `RESOLD`.
- **A Purchase Id on no purchase line is no purchase** (reading): the line is unmatched and its note names the Id.
- **A purchase with nothing to share by** (reading): when the sales lines sharing a purchase add up to 0 (a sale and
  its credit note), the purchase is shared over them equally, so it is still counted once. Change it in
  `sales_purchase_match` (db/schema/diligence_margins.sql).
- **The bridge reads the standalone statements** (reading): the registers and trial balance are the company's own
  books, so the gross margin and reported EBITDA steps take scope `standalone`.
- **The ledger material margin needs a material or stock ledger** (reading): with revenue ledgers confirmed but none
  confirmed to cost of materials, purchases of stock-in-trade or the change in inventories, the margin is empty with a
  note, never revenue less 0. The statements' gross margin is empty only when they state neither cost of materials
  nor purchases of stock-in-trade: a trading company states only the second, and a line the statements do not show
  (often the change in inventories) adds nothing.
- **Half-years recognise lines under the recast's rule** (reading): "from invoice dates under the engagement's
  `revenue_timing`" is read as the recast does it: a line with a usable service period is recognised under the rule,
  any other on its invoice date. Under `service_days` the first loaded half lacks the part of earlier-billed lines
  that falls in it (no register before the engagement is read). Change it in `fin.diligence.halves`.
- **A stub half is shown once it has ended** (reading): FY26-YTD-SEP shows FY26-H1; a stub ending in December shows
  no FY26-H2, as half of it is missing. Change it in `register_halves` (db/schema/diligence_halves.sql).
- **Coverage of a prior month** (reading): a month is covered when a loaded registers file's period contains it.
  The stub's own months are checked the same way, so a stub with no register loaded shows no stub figure, not 0.
  Change it in `stub_vs_prior`.
- **Shown in `fin analytics` and `fin reconcile`** (reading): as row 3's views, not yet in the diligence and FDD
  reports or the customers dashboard page; the databook (row 7) is where the revenue tables gather.
- **Revenue by class with a stub** (fix): `revenue_by_class` failed on a stub sales line (the prior-year lookup was
  computed for the stub's name); it now looks up the prior year only for annual periods.

For the client:

- Do the registers carry a Purchase Id on every resale and hardware line, and on own-service lines never? A low
  coverage changes how far the transaction margin can be read.
- Which margin does the team quote as "gross margin" for this business, and does it include the change in inventories?

## Row 5: duplicate customers, groups and the customer profile (2026-12-01)

- **Legal-form words are a fixed list, not a playbook rule** (reading): Pvt, Private, Ltd, Limited, LLP, Inc,
  Incorporated, Corp, Corporation, Co, Company, PLC, LLC and The are ignored when names are compared. The list only
  makes a proposal; the user confirms every merge, so a wrong match costs one rejection and never changes a figure.
  Change it in `fin.diligence.customer_merges.LEGAL_FORMS`.
- **A cluster merges into its earliest token** (reading): customers joined by a shared name or customer id, directly
  or through another, are proposed into the lowest token (or one that already keeps merged customers). Each merge row
  keeps the pair the user decided; `customer_merge_map` follows a chain (a merge into a customer merged since) to its
  end, so rejecting a confirmed merge undoes that one only (review fix). Change it in
  `fin.diligence.customer_merges.find_duplicates` and `merge_map` (db/schema/customer_links.sql).
- **Evidence class of the customer figures** (reading): concentration, the trail and the profile take the class of
  their lines (an audited period confirmed, the stub management); the concentration with the waiting merges applied is
  an inference. A confirmed merge or group is the user's decision, so it does not lower the class.
- **A rejected pair stays rejected** (reading): `fin customers duplicates` never proposes a customer that has a merge
  row, so the user is not asked twice. A confirmed merge can be undone by rejecting it.
- **The merged customer keeps the kept token's sector and pass-through standing** (reading): a merged line is
  pass-through when either token is on the list; its sector and non-customer mark are the kept token's.
- **"Merged and unmerged side by side" means as if the waiting merges were confirmed** (reading): the confirmed merges
  always apply; `fin analytics` adds the concentration with the proposed merges too, labelled an inference, while any
  wait. Change it in the `concentration_if_merged` entry of `fin.diligence.analysis_tables`.
- **The group basis is its own view** (reading): `group_concentration` beside `customer_concentration` rather than a
  basis column, so the views, metrics and management figures that read one row per period and segment do not change.
  Only confirmed groups count.
- **Top 100 and 300 are plain columns** (reading): the spec's "top 100 and 300 with `size_bands`" is read as top 1,
  5, 10, 20, 100 and 300 shares on both bases, with the size bands in the customer profile (item 9). A company with
  fewer customers shows the whole segment (share 1).
- **A group name is its own mask kind** (reading): `GROUP-0001` never takes nor gives the token of a customer or
  vendor with the same text, like a bank account number. A reason or source that names a masked name is refused, so
  free text stored as filed cannot carry a group's or a party's name.
- **The trail is the top 10 of each year** (reading): every customer that was in a year's top 10 core customers,
  with its rank in every annual period; the first loaded year has no new or lapsed mark.
- **Tenure counts years with any core line** (reading): among the loaded annual periods up to the one shown; the
  customers billed in the first loaded year are counted, as their tenure may be longer.
- **A customer billed in two locations counts in both** (reading): location rows add up to the revenue, not to the
  customer count. Change it in `customer_profile` (db/schema/customer_profile.sql).
- **Duplicates and groups are run from chat** (reading): `fin customers duplicates` and `group` are Claude's to run;
  the user's decisions are on the Mappings screen.

For the client:

- Do the registers carry a customer id that is stable across years? It decides how much the id match finds.
- Are there legal-form words or abbreviations in the client's customer names beyond the list (an Indian "Pvt. Ltd."
  spelt another way)? Each adds a word to `LEGAL_FORMS`.
- Which group view prices concentration for the team: customers or groups? Both are shown; the reports carry both.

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

## Row 8: information request list, tax readings, headcount (2026-11-30)

- **The commands are `fin requests list|set|export`** (reading): the spec wrote `fin requests <co>`, but a command
  group cannot also take the company as its own argument. Change it in `fin.cli.requests`.
- **The user's list replaces fin's entirely** (reading): a `templates/data_pack.toml` in the data folder is the list, so
  a company's pack is the user's file, never a list a developer edits. Change it in `fin.diligence.requests.list_path`.
- **Notes and statements count as received by period** (reading): statements by the fiscal year of a loaded document
  whose basis is audited (a provisional document, or one whose basis is not stated yet, is not the audited statements
  the list asks for; `fin document basis` sets it), notes by any non-tax disclosure reading of the period, the tax
  readings by their own kind. Change it in `fin.diligence.requests.covered`.
- **Due dates are set by the user only** (reading): fin records the date given and never derives one. Change it in
  `fin.diligence.requests.set_due`.
- **26AS is compared with the ledgers confirmed as `tds` that have a debit balance** (reading): TDS receivable is an
  asset; with no such ledger the comparison says so instead of a difference. Change it in `fdd_disclosures.sql`
  (`tds_credits`).
- **A tax audit related party payment is its own `rpt_vs_books` line** (reading): the notes and the tax audit report
  are two disclosures, so each is compared with the books on its own. Change it in `fin.disclosures.rpt`.
- **The tax readings are not FDD report schedules** (reading): they are comparisons, not contingencies. Change it in
  `fin.disclosures.data.section_data`.
- **Top earners are the ten highest CTCs on roll** (reading), and their shares are not derivable when any CTC is blank.
  Each CTC is shown with the unit the user confirmed for its snapshot, or "unit not confirmed". Change it in
  `headcount.sql` (`top_earners`).
- **Form 26AS credits are `management` evidence** (reading): a Claude reading of a document with no audited basis, so
  never `confirmed`; whether it is trusted is the user's decision. Change it in `fdd_disclosures.sql` (`tds_credits`).
- **Leavers are blank, not zero, when attrition is not derivable** (reading): with no listed leaver and no earlier
  snapshot the count is not known. A snapshot with nobody on roll shows a headcount of 0. Change it in `headcount.sql`.
- **The snapshot before a period is one dated within 31 days before it starts** (reading): a year-end master is dated
  the last day of the year. Change it in `headcount.sql` (`payroll_snapshots`).
- **No payroll file is E840** (reading), as `payroll_vs_gl` refuses: a headcount needs one. Change it in
  `fin.diligence.headcount.collect`.

For the client:

- Which items belong in the minimum data pack, and their priorities? fin's list is a starting point; your own
  `templates/data_pack.toml` replaces it.
- Is 26AS compared with the right ledgers: TDS receivable ledgers you confirm as `tds`?
- Are ten top earners enough, and should headcount be by department or vertical (playbook rule
  `headcount_function`)?

## Row 7: adjustment views and the versioned databook (2026-11-30)

- **"Adjusted EBITDA" is the both-view total** (reading): `adjusted_ebitda`, `accepted_adjustments`, the adjusted P&L
  and the EBITDA-to-cash walk apply only adjustments labelled `both`; `investor_ebitda` and `seller_ebitda` add the
  one-view ones. A figure both sides accept stays one figure. Change it in `diligence_views.sql`.
- **The bridge ends in two rows, investor then seller** (reading): the single `adjusted` row is gone, so no total
  sits between the two views. Change it in `ebitda_bridge`.
- **An adjustment step takes its period's EBITDA class** (reading): from `adjusted_ebitda`, read once per bridge
  (it was read four times). Change it in `ebitda_bridge`.
- **A recast proposal is `both`** (reading): the recast restates revenue timing, which neither side disputes.
  Change it in `fin.reconcile.recast_run`.
- **A walk sheet without a View column is refused** (reading): E847, as for any required column, so no adjustment is
  labelled by default. Change it in `fin.diligence.adjust_import.REQUIRED`.
- **E873 for a databook without an engagement** (reading): the same code as the diligence report, as the cause and the
  fix are the same. Change it in `fin.diligence.databook_data.collect`.
- **The statements sheet is long form** (reading): one row per figure with its evidence class and source beside it;
  the wide layout stays in `fin export`. Change it in `fin.diligence.databook_book`.
- **Revenue by class and retention on every basis** (reading): row 3 merged first, so the Revenue by class sheet is
  `revenue_by_class` and the Retention sheet is `retention_bases` under playbook rule `size_bands` (named on the
  Summary); a figure resting on a proposed product class is `inference`. Change it in
  `fin.diligence.databook_data.TABLES`.
- **The register check needs audited revenue** (reading): the audited sales register total is compared with revenue
  only when revenue's class is `confirmed`; otherwise the row is `not computed` and says why.
- **A sheet whose view has no class takes it from its basis** (reading, reviewer): Working capital, Net debt and
  Concentration use `evidence_class` on the view's `basis`; Retention is `confirmed` as it reads audited registers
  only, `inference` when a proposed product class is under it; Management vs books is `management` (the claim), with the books figure's source named beside it. Change it
  in `fin.diligence.databook_data.TABLES` (`evidence`).
- **The data hash covers the rows, not the run** (reading): the same data gives the same hash; the run id and time
  are in the manifest beside it.

For the client:

- Should a seller-only adjustment ever show in the diligence report's headline figure, or only in its bridge?
- Is a databook per run enough, or should a databook be marked as the one sent?

## Audit fixes: the rules in force (2026-12-01)

- **The latest engagement's rules stay in force after it closes** (reading): a figure already reported for an
  engagement must not change because the engagement was closed, so `fin.playbook.rule` and `rule_values` read the
  confirmed entries of the latest engagement, open or closed, until the next one is opened. Change it in
  `fin.playbook.resolve.in_force_id`.
- **A closed engagement's proposal is not waiting and is not confirmed** (reading): it is not counted on Home and
  confirming it is E711; it is rejected, and the user's decision is recorded for the open engagement. Change it in
  `fin.playbook.resolve.proposed_count` and `fin.playbook.entries`.
- **An entry confirmed by hand is marked, not dropped** (reading): a confirmed entry that differs from its last
  `item_changes` record is read as written (the file is the user's), and `fin playbook list` and the Playbook
  screen mark it "confirmed outside fin" until it is withdrawn. Change it in `fin.playbook.store.changed_outside`.

For the client:

- Should a new engagement start with the previous engagement's rules, or with fin's defaults until the user decides?
- Should the top vendors whose contracts are checked have their own count, apart from `top_customers`?

## Audit fixes: one customer identity, one revenue split, true evidence classes (2026-12-01)

- **One sales-lines view** (reading): `sales_lines` is the latest engagement's loaded sales register lines with the
  merged customer, the filed token, the segment (`core`, `passthrough`, `non_customer`), the product class and
  `provisional` (a proposed class). The revenue split, the customer and product views, retention, the profile, the
  halves, the run-rate, purchase matching, contract coverage and the order book all read it; `customer_standing` gives
  each token its merged customer and segment. It replaces `engagement_sales_lines` and the per-view segment rules.
- **A merged line is pass-through when either token is on the list** (reading): a line filed under a token merged into
  a pass-through customer, or a pass-through token merged into a core customer, is pass-through. The segment never
  moves revenue out of pass-through because of a merge; the sector and the non-customer mark are the kept customer's.
- **Non-customer revenue is its own column of the split** (reading): `revenue_split.core_revenue` leaves out
  non-customers, as `customer_revenue` does; `non_customer_revenue` shows them, so sales revenue is still the sum of
  the three.
- **`basis` on register and trial-balance views is evidence** (reading): a period is `audited` only when a loaded
  document of that fiscal year has basis `audited` (macro `books_basis`); a filed basis of
  `audited` alone no longer makes a figure `confirmed`. Views select annual periods by the new column `annual`,
  so no figure is hidden when its year is unaudited; it is shown as `management`.
- **A proposed class is inference everywhere** (reading): the halves, the run-rate, retention and the
  sales-to-purchase coverage mark a figure that rests on a proposed product class `inference` (provisional).
- **One gross margin** (reading): the metric `gross_margin` and the bridge's gross margin use one rule
  (macro `goods_cost`): empty only when the statements state neither cost of materials nor purchases of
  stock-in-trade, so a trading company now has the metric instead of no figure.
- **Contracts follow merges** (reading): a contract filed under a token merged into another customer covers the kept
  customer in `contract_coverage` and the order book.
- **Tie checks** (reading): databook check 5 is core revenue of the customer views less core revenue of the split.
  The halves are not a databook check, as under `service_days` they differ from the year by design: `halves_vs_year`
  shows the difference per year and segment in `fin analytics`, and it is 0 on invoice dates.
- **Retention once** (reading): `customer_retention` is the `customer` basis of `retention_by_basis`, not a second
  computation.

For the client:

- When no audited statements are loaded for a year, its register and trial-balance figures read `management`. Is that
  how the team wants a year whose accounts are not yet audited shown?
- Is the gross margin the team quotes for a trading company revenue less purchases of stock-in-trade and the change in
  inventories?
- When a customer is merged into a pass-through customer (or the reverse), should all of its revenue be pass-through, as
  fin now reads it?

## Audit fixes: the analyses in the reports, the screens and the databook (2026-12-01)

- **One registry of analysis tables** (reading): `fin.diligence.analysis_tables.ANALYSES` names each table (title,
  view or macro, basis, evidence column, rules, outputs) and `fin.diligence.analyses.read` reads it for `fin
  analytics`, the reports' Analyses section, the databook and the Analyses screen. It replaces the per-output lists
  (the analytics views, the databook's tables, the report's customer views) and the per-table modules (retention,
  customer profile, halves and margins collectors, the report's customers section). Change a table there.
- **The health report shows its own subset** (reading): the registry's `health` output (concentration, groups,
  retention, sector mix, PVM) is the health report's describe-only section, as before; the diligence and FDD reports
  carry every table marked `reports`. The FDD report gains the section, placed before the narrative's own sections.
- **The bridge groups by view** (reading): reported EBITDA, the adjustments in both views, a subtotal "Adjusted EBITDA,
  both views", then the investor-only adjustments and their total, then the seller-only ones and theirs, so a reader
  sees which adjustments each total adds. Change it in `ebitda_bridge`.
- **The halves against the year stay a sheet, not a check** (reading): as under "Tie checks" above, the difference is
  the timing under the rule; the databook shows `halves_vs_year` as a sheet with its basis.
- **Names in the user's own words are kept** (DILIG-15, reading, no change): the group reason guard protects a mask fin
  creates from Claude's text; claims and playbook entries are the user's words, stored as filed (owner decision
  2026-11-26).
- **The report placeholder is `{{section:analyses}}`** (reading): it was `{{section:customers}}`; a data-folder
  template that still names the old one is refused (E605) rather than silently dropping the tables.

For the client:

- The diligence and FDD reports now carry every analysis table (customer, product, margins, half-years, fixed assets).
  Is that the length the team wants, or should some stay in the databook only?
- Should the shipped information request list ask for the stock register by default?

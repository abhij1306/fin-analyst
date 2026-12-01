# Diligence

How fin behaves in a diligence engagement (D1-D9). Reference documents, rebuilt statements and the differences list:
[differences.md](differences.md); forensic tests: [forensic.md](forensic.md). The rules and concepts (queried never fixed, gates, drafted never sent, masking, the threshold, the
stub, pass-through) and the gate table are in [product.md](product.md#diligence); financial due diligence (F1-F8) is in
[fdd.md](fdd.md); commands in [commands.md](commands.md); the tables in [development.md](development.md#data-model).

Every diligence command that changes data first backs up the company database to `backups/<run_id>/`, and every row
added and status change is appended to `diligence_events`. The diligence, FDD, forensic, source-file, reconciliation
and mapping tables are refused by `fin sql --write` (E806; nothing runs and the refusal is logged in `queries`).

## Engagement, queries and adjustments

- An engagement holds the annual periods in scope, an optional stub, the query threshold and the credit terms; at most
  one is open. `config.toml` needs a `[diligence]` table: `query_threshold` (default 100000.00 rupees) and
  `adjustment_categories`.
- `fin engagement open` works on a company with nothing loaded yet: it creates the company's database. Every
  engagement, query and adjustment command but `engagement open` needs an open engagement (E803: the message names the
  open command with the fiscal years of the statements loaded, or asks which years are in scope when none are), except
  `fin query list` and `fin adjust list`, which print "<co> has no open engagement: no queries" (or adjustments; `[]`
  with `--json`) and exit 0.
- A query goes draft, approved, sent, answered, closed, or withdrawn before closed. It is raised by hand or from a
  finding, copying the finding's period, scope, difference and sources without changing it. `fin query sent` only
  records that the user sent it. An unknown id or a status change not allowed is E805; so is a wording over 2,000
  characters, and a query raised by hand whose wording, amount, period, scope and sources match a draft of the
  engagement (one draft, however often the form is sent).
- An adjustment has signed effects in rupees for a period of the engagement, a scope and a category from
  `adjustment_categories`: a revenue effect, a cost effect and the EBITDA effect `amount`, which must equal revenue
  effect minus cost effect; optionally a dictionary account, and `from_account` with `moved_amount` for a
  reclassification between cost accounts; and evidence (a query, a finding or a source reference). It goes proposed,
  then accepted or rejected. An invalid adjustment is E804.
- A reclassification with revenue and cost effects of the same size has no EBITDA effect and changes the margin on
  adjusted revenue; one between two cost accounts has no effect on any total.
- **Walk sheet** (`fin adjust import <co> <file> [--sheet]`, or the Queries screen): one proposed adjustment per row
  of a .csv, .xlsx or .xlsm (the first sheet unless `--sheet`). The first filled row is the header: `Period`, `Scope`,
  `Category`, `Description`, `Revenue effect` and/or `Cost effect` (at least one column, and a value in each row),
  optionally `Account` and `Source reference` (any case; `_` reads as a space). Each adjustment's evidence is the file
  and the row's description cell (`walk.xlsx Walk!G5`), then the source reference. Every row is checked as
  `fin adjust propose` checks it before any is added: one bad row, an unknown column, a missing sheet, or a sheet
  already imported into the engagement (a row's evidence is already an adjustment not rejected) is E847, naming the
  row, column or sheet, and nothing is imported. The file is archived like an ingested document.

Views, on the latest engagement (open or closed) and its annual periods, also in `fin sql`:

- `adjusted_ebitda`: reported EBITDA (exactly the `ebitda` metric) plus accepted adjustments, proposed ones summed
  beside it and not applied; adjusted revenue, the accepted revenue and cost effects, and margins (the adjusted margin
  on adjusted revenue).
- `ebitda_bridge`: reported EBITDA, the accepted adjustments in both views (by id, with their effects), the subtotal
  "Adjusted EBITDA, both views", then the investor-only adjustments and the investor total, then the seller-only
  adjustments and the seller total; each step with its evidence class. `ebitda_to_cash` has a `class` too (the
  adjustments' and the cash flow lines' weaker).
- `ebitda_to_cash`: EBITDA, non-cash and other, working capital change, taxes paid, other operating, CFO, capex, free
  cash flow, cash conversion on reported and adjusted EBITDA. The lines add up to CFO exactly; a missing input makes
  the lines using it NULL; a taxes-paid line not mapped is 0 only when CFO equals cash generated from operations.
- They have a row per period in scope and scope (the scopes with metrics or adjustments in those periods, else the
  company's scopes, else standalone), so a period without data shows with NULLs. `fin engagement bridge` shows them in
  the display unit (JSON in rupees); E803 when the company has no engagement.

- `adjusted_pl`: the P&L of the latest engagement's annual periods, reported and adjusted per account, period and scope
  (every annual account; a balance sheet or cash flow account is as reported with adjustment 0). Accepted adjustments
  land on `revenue` and `total_income` (revenue effect), `total_expenses` (cost effect),
  `profit_before_exceptional_items`, `profit_before_extraordinary_items` and `pbt` (the EBITDA effect); a
  reclassification moves `moved_amount` from `from_account` to `account`. Proposed adjustments are not applied; a line
  with no reported figure has no adjusted figure.

`fin status` shows an open engagement's queries by status, proposed adjustments and gate states.

## Gates

Gates are approved in order. `fin gate approve` appends a `gate_approvals` row with the sha256 of the gate's inputs
and a `gate` row to `diligence_events`; it refuses (E802, exit 3) while the checklist fails or an earlier gate is not
approved. `fin gate status` says which input changed. A command whose gate is not approved refuses (E801, exit 3),
checked in the same transaction as its change.

**Gates off for a test data folder** (owner, 2026-11-29): `config.toml [diligence] gates = "off"` lets every command and
screen action that needs an approved gate run without one (`fin adjust accept|reject`, `fin recast run`,
`fin engagement close`), through the one gate check (`fin.diligence.gates.require`). The default, and a file without the
key, is `"on"`; any other value is E002. The checklists, states and reopen rules are computed as before,
`fin gate approve` works as before (E802 included), and nothing is recorded as approved by the setting, so turning it
back on refuses again whatever the user did not approve. While it is off, `fin gate status`, `fin engagement status`,
the Gates and Engagement screens, the diligence and FDD reports (above the gate table and in their data file),
`fin doctor` (a warning on its config line) and the eval bundle's doctor summary each carry one line saying so
(`fin.wording.gates_off`). Use it only in a throwaway data folder.

- **G1 Ingestion**: every annual period in scope has mapped figures in `current_facts`, no held documents, no mapping
  items waiting. Stated figures are listed for the user and do not fail it, but a stated figure alone does not cover a
  period. Inputs: every `current_facts` value by account, period and scope, and the stated figures. With source files,
  also the trial balance checks ([below](#ledger-mapping-and-the-trial-balance-checks)), the payroll unit confirmed and
  the bank parses tied.
- **G2 Reconciliation**: no query in draft, and once a bank statement is loaded `bank_vs_invoices` and `bank_vs_tb` ran
  on current data with every line at or above the threshold in a query; the required reconciliations ran
  ([below](#reconciliations)). Inputs: each query's id, wording and whether it is a draft, and the latest
  reconciliation runs, so a new or edited query reopens it and sending, answering or closing one does not. Unlocks
  `fin adjust accept|reject`.
- **G3 Recast**: once a sales register is loaded, for every annual period the recast ran on current data, every
  undated sales invoice at or above the threshold is in a query, and the period's recast difference has a proposed or
  decided `recast` adjustment. Unlocks `fin engagement close`.

There is no adjustments gate (owner decision, 2026-11-30). What it checked is the engagement's **open items**, a list
that never blocks a command, shown by `fin engagement status` and on the Engagement screen (one function,
`fin.diligence.open_items.items`): proposed adjustments; accepted adjustments whose evidence is withdrawn (no source
reference, and the query withdrawn or the finding resolved or superseded; they still apply); proposed net debt items,
net debt classes, tax classes and related-party links; draft FDD findings. `fin adjust accept` still refuses an
adjustment without live evidence (a source reference, a query not withdrawn, or a finding open or accepted) (E805).
Each accepted adjustment's evidence status, live or withdrawn, shows in `fin engagement bridge`, on the Bridge screen
and in the report's adjustments table.

`fin engagement close` needs G3, except an engagement with no queries and no adjustments, which closes without its
gates. Open items do not stop it. With the gates off, close says so. Once the latest engagement is closed, confirming or rejecting a ledger mapping, net debt class or tax class
refuses (E803) until a new engagement is opened; a company with no engagement decides them freely.

## Source files

`fin ingest <co> <file> --kind trial_balance|ledger_vouchers|registers|payroll|bank [--profile <name>]` loads one
Tally export, registers workbook, payroll workbook or bank statement (one file, no `--force` or `--reading`) for the
open engagement (E803 without one). Each row keeps its file and sheet + row. One transaction per file; a later file of
the same kind and period supersedes the earlier one and its findings; the same file again in the same engagement is
E105, even when superseded (the message then says to save it as a new file and load that). Source files belong to the
engagement they were loaded into and do not carry over: a new engagement loads them again (the same file is allowed),
and states a payroll file's unit again; a data-room row loaded into an earlier engagement is planned again while a
new one is open, so the next data-room load puts it into the new one. Ledger mappings are the company's and carry over. `fin reconcile` in a new
engagement with no source files while an earlier one has some says so (E840). A duplicate, layout, period or refusal
error stops the command and loads nothing.

- **Column profiles** (shipped in `templates/profiles/`, the user's confirmed ones in `shared/dictionary.duckdb`):
  header text to field over `header_rows` rows, date formats, period pattern, unit, rows to skip, group rows (bold)
  and nesting (indent), the Ledger Vouchers block field. Of those whose required headers are found, the one that
  finds the most fields is used; none is E807 (listing the title and header lines, never data rows): Claude proposes
  a mapping (`fin profile propose`), the user confirms it, and the file is loaded again
  ([product.md](product.md#column-profiles), [development.md](development.md#write-a-column-profile-draft)).
- **Trial balance and Ledger Vouchers**: the period comes from the export's header lines and must be one full fiscal
  year of the engagement (E808); basis `audited`. A trial balance with no ledger rows is E809 (ask for the Detailed
  export). A group whose net closing balance is not the net of its ledgers is a finding (`tb_group_sum`), rows kept as
  filed. Ledger Vouchers need their period's trial balance first (E811); every ledger block is kept, even with no
  voucher lines; an undated row with amounts that the profile does not skip is E204 (a date in another format is never
  dropped). The outcome lists the trial balance ledgers missing from the Ledger Vouchers and the reverse. A ledger
  block whose printed closing balance is not its printed opening plus its vouchers (debit - credit) is a finding
  (`ledger_block_sum`), rows kept as filed; only the rows the profile names `opening` and `closing` are read for it.
- **Registers**: one billing-system workbook with a sales and a purchase sheet, found by header whatever the sheet
  names. Each invoice line is a row with ids, Amount in Rs before GST and the other columns as filed. The register has
  no period header: its period names the fiscal years of its first and last invoice date, basis is `unaudited` when any
  date is in the stub (the load says the file is the stub, or that it reaches into the stub), lines outside the
  engagement are loaded and counted, and a later registers file supersedes the
  earlier whatever its period. The same invoice number twice (sales: by number; purchases: by vendor and number) is a
  finding (`register_duplicate_invoice`, the repeated line's amount as the difference), both rows kept; a query raised
  from it is E881 when its period is not a year or the stub of the open engagement. A row that is not an invoice line
  is E813.
- **Fixed-asset register** (`--kind fixed_assets`, `fixed_asset_register.toml`): one row per asset in
  `fixed_asset_lines` (asset id, description, class, date put to use, opening cost, additions, disposals, the year's
  depreciation, closing accumulated depreciation, rate, useful life), period from the header like a trial balance
  (E808); a row with no asset id or no class, a date put to use that is not a date, or no asset row is E882 (an amount
  that is not a number is E204). A blank amount stays NULL. A class whose rate or useful life differs from the
  previous loaded register that has the class (the finding names both periods) is a finding (`fa_rate_change`). `fa_additions` sets the register's additions beside the cash flow's capex and the debits and
  movement of the ledgers confirmed to fixed-asset accounts; `fa_depreciation` gives gross block, additions,
  depreciation, capex to depreciation and the cost and share of fully depreciated assets. A missing side is NULL with
  a note, never 0. Both carry a `class` (the register's basis; `fa_additions` with the cash flow's capex) and reach
  `fin analytics`, the Analyses screen and the databook through the analysis registry.
- **Stock register** (`--kind stock`, `stock_summary.toml`; SPEC-23 row 7): one row per item in `stock_lines` (item,
  stock group, unit of measure, godown, opening, inward, outward and closing quantity and value), period from the
  header; a row with no item, group or unit, or no item row, is E883. New stock groups wait for an inventory class
  (`fin map stock`, `fin review --stock`; E885 for a class that is not an account under inventories). The closing
  value is compared with inventories in the statements (`stock_vs_inventories`); a difference above the
  cross_document tolerance is a `stock_differs` finding ([product.md](product.md#operating-figures-stock-and-reference-packs)).
  An item whose closing quantity is not opening + inwards - outwards is a `stock_movement_differs` finding
  (`stock_movement`), never a repair.
- **Hygiene checks** (SPEC-22 item 8; they flag, never repair): a register date outside the engagement that falls
  inside it with day and month swapped (day 12 or less, day and month differ) is `register_date_swap`; Ledger
  Vouchers whose last voucher is more than `books_end_days` (playbook rule, default 31) before the period end are
  `books_cut_short`, naming the period's trial balance; a trial balance whose debits and credits do not net, or with
  no profit and loss ledger, is `tb_unbalanced`. The rows load as filed.
- **Payroll** and **bank statements**: [below](#payroll) and [below](#bank-statements).

### Masking

Only the client's fields are tokens: the registers' customer, vendor, handler and submitted-by and the orderbook's
customer (`CUST-0001`, `VEND-0001`, `USER-0001`), payroll's employee name and code (`EMP-0001`, `ECODE-0001`) and a bank
account number (`ACCT-0001`), and the parent group Claude proposes for a customer (`GROUP-0001`, its own kind: it
never shares a token with a name of another kind). The same value keeps its first token in every file, whatever kind it is found as later.
The trial balance and Ledger Vouchers (ledgers, party ledgers, particulars), bank remarks and references, the other
register columns and all free text (contract terms, FDD text, query answers, reasons stored with proposals) are
stored as filed or written.

Party matching: a ledger, a Ledger Vouchers particulars or a bank line that names a register customer or vendor is
matched to its token through `mask_values` (case and spaces ignored; in bank text as whole words; a name first masked
as an employee or user is a party when its token is on a loaded register, orderbook or GSTR-2B line). The register vs
ledger and bank reconciliations and the view `related_party_matches` use it. `fin sql` cannot read `mask_values`
(E810; [product.md](product.md#questions-fin-sql-and-saved-metrics)): a comment between a name and its `(` does not
hide it, and `query_table` and `read_duckdb` are refused wherever they appear.

## Pass-through and the revenue split

`fin engagement passthrough` sets the user's list of pass-through customers (setting replaces the list; E845 for a
token not on a loaded sales register); with no options it shows the list and the split. The views are company-level
(registers have no scope), on the latest engagement's loaded registers, by the engagement period of the invoice date
(NULL outside it):

- `sales_lines`: every sales line of those registers with the merged customer (`customer`; `filed_customer` keeps the
  token it was filed under), the segment (`core`, `passthrough`, `non_customer`: a line is pass-through when its token
  or the customer it is merged into is on the list), the product class with `provisional` for a proposed one, `annual`
  (an annual period, not the stub) and `basis` (`audited` only when a loaded document of the year is audited). Every
  register view below reads it, so all count one customer in one segment.
- `revenue_split`: per annual period and the stub, sales revenue, core, pass-through and non-customer revenue (core
  leaves both out, as the customer views do), the pass-through lines
  with a Purchase Id (software or licence) and without (services), `linked_purchase_cost` (the purchase lines of those
  Purchase Ids, each counted once), and `core_revenue_growth` on core revenue against the previous annual period in
  scope (NULL for the stub and the first period).
- `passthrough_lines`: each pass-through sales line (merged customer) with the purchase its Purchase Id points to, with both sources.

Claude proposes the `normalisation` adjustment (revenue effect minus the pass-through revenue, cost effect minus the
linked purchase cost); the user accepts it.

## Ledger mapping and the trial balance checks

- A trial balance load adds its new ledgers as pending. `fin map ledgers <co>` lists them; with a JSON file it stores
  Claude's proposals (ledger, account, confidence, reason; the account must be a balance sheet or P&L account in
  rupees, else E304). `fin review ... --ledgers` is the user's decision (`--account` chooses another); a confirmed ledger
  is changed only by the user; a rejected ledger stays unmapped until a new proposal (confirming it is E304). A
  confirmed ledger stores its account's statement and side (debit or credit, from the dictionary tree's top lines).
- **`tb_vs_statements`** (`fin reconcile <co> tb_vs_statements [--period]`): per annual period with a loaded trial
  balance, ledger balances roll up to the nearest of their account and its subtotals that is a detail line of the
  standalone statement (`current_facts`, a stated figure included with source `stated #<id>`); the P&L ledgers also roll
  into `other_equity` (Tally lists the year's income and expenses beside the opening Profit & Loss A/c). Each line is
  `matched`, `difference`, `left_only` or `right_only` (a figure on one side only is never matched, even a zero), plus
  `unmapped` per unmapped ledger. A line at or above the threshold gets a draft query unless a ledger is unmapped (a
  draft from an earlier run with the same account and difference is kept); lines below are listed. A draft whose line
  is not in the new run is listed as stale; fin never withdraws it. E812: a period not annual, no trial balance or no
  statement figures.
- **The stub** (`fin engagement open ... --stub FY27-YTD-SEP`): the year to date of the fiscal year after the last
  period (a bad stub is E808). Its exports load with basis `unaudited`; the view `stub_figures` rolls its trial balance
  up by confirmed mapping, labelled "unaudited management accounts", never annualised. A command that takes
  `--period` (`fin query raise`, `fin engagement bridge`, `fin forensic run`) takes the stub's name too (the bridge has
  no stub rows: adjustments are per annual period).
- **G1's trial balance checks**, once the engagement has a source file or a stub: a trial balance and Ledger Vouchers
  per period and the stub; every trial balance ledger in its Ledger Vouchers (a ledger block, even with no voucher
  lines); every ledger mapped; each annual period's latest `tb_vs_statements` on current data with every line at or
  above the threshold in a query; the stub marked unaudited. The source files, ledger mappings and latest
  reconciliations are G1 inputs.

## Reconciliations

`fin reconcile <co> [name] [--period]` runs one reconciliation, or with no name every one whose inputs are loaded, for
the annual periods and the stub. Each run stores the hash of what it compared, and its lines (by level and key) are
`matched`, `difference`, `left_only`, `right_only`, `unmapped`, `fx` or `not_reconciled`, with `needs_query` when at or
above the threshold. A line is `matched` only when both sides are there and equal: a zero on one side only is
`left_only` or `right_only`. In the GST reconciliations a month with no entries in the books or register booked 0, so
a return month of 0 with nothing booked is `matched`. A `not_reconciled` line, or one with neither side, has no
difference (stored empty, shown n/a, never counted as 0); a line with no rupee value is listed, never queried.

- `sales_register_vs_gl`, `purchase_register_vs_gl`: register Amount in Rs against the Ledger Vouchers entries of the
  ledgers confirmed to revenue, or to purchases of stock-in-trade and cost of materials; month, party and invoice
  lines; a foreign-currency invoice differing only by rate is an `fx` line.
- `gl_vs_tb`: Ledger Vouchers movement against the trial balance, per ledger; `not_reconciled` without a prior trial
  balance.
- `payroll_vs_gl`: annual; an employee with a blank CTC (or gross, when that is the measure) makes the payroll figure
  unknown, so the line is `not_reconciled` naming the rows, never compared as 0.
- `sales_vs_purchases` (SPEC-22 item 5; not a G2 input): every core sales line of the period against the purchases
  it resold, matched by Purchase Id (view `sales_purchase_match`). A purchase (its Purchase Id's lines added up) is
  counted once; on several sales lines it is shared over them in proportion to their Amount in Rs, each share rounded
  once on the running total so the shares add up to the purchase, and each line names its share. Lines: `coverage`
  "matched sales" (core sales against matched sales; the note gives the coverage and the transaction margin) and
  "no purchase: <class>" per revenue class (own services expect none; a product with no class is not known);
  `match` per matched sales line (left sales, right its purchase cost, the difference is its transaction margin;
  never queried); `invoice` per resale or hardware invoice with no purchase (no Purchase Id, or one on no purchase
  line), `left_only`, for `fin query raise --items` at or above the threshold. E840 without a purchase register or a
  core sales line in the period.
- The bank, recast, walkthrough, cut-off, orderbook, GST and related-party reconciliations are described with their
  sources below and in [fdd.md](fdd.md).

fin drafts no query for these (only `tb_vs_statements` drafts its own): `fin query raise <co> --items 12,13 --question
"..."` makes one draft from lines of one period (E841, E842); a rerun keeps a query on a line whose level, key, kind and
amounts are unchanged, and the new line takes the earlier one's place in the query, so the export counts it once. A
line that changed stays in its query as the earlier run had it: the rerun lists each such query with the line now in
its place ("query #5 (approved) holds [item #597] invoice INV-1 of an earlier run, which changed: then ...; now ..."),
fin withdraws nothing, and `fin query export` refuses while an approved query holds one (E862): withdraw it and raise
the current lines again.

Beside its counts each result shows its totals: over the detail lines in rupees, each side's amounts and the
differences added without their signs, and the differences as a percentage of the larger side ("within 0.7% of the
larger side"; owner decision 12b, 2026-11-30). A line that compares nothing (a figure is missing) is not added as 0: it
is left out of the totals and the result says how many lines it left out. It is computed, never typed, and changes
nothing that is queried: the
threshold per line stays the only rule. G2 requires every reconciliation whose inputs are loaded to have run on current data with every
`needs_query` line in a query (E840: an input missing or a ledger not mapped).

## Service-period recast

`fin recast run <co> [--period FY25]` recognises each sales register line's Amount in Rs (before GST) under the
playbook rule `revenue_timing` (`fin playbook`; `fin.reconcile.timing`), named with its value and source in each
period line's note, the run's output, the adjustment and the reports. A change of the rule makes the run stale.

- `service_days` (fin's default) spreads the amount over its service start and end dates by service day.
- `annual_slices` cuts the service period into contract years from its start; each year's share (by its days) is
  recognised in one month: the first year in the month billed, each later year in the month it starts, never before
  the line is billed. A line of a year or less is one slice, recognised when billed.

Each month's share is rounded once, half up, on the running total so the months
add to the amount (the cut-off's before-year-end part and the backlog round the same way). The months a period holds
come from `engagement.fiscal_start_month`. It compares each annual period's recast with the register by invoice date,
as the reconciliation `service_recast` with levels `period` (left recast, right booked, the difference is the revenue
effect; with no line dated in the period, booked is missing, not 0), `month`, `schedule` (per invoice whose recast and
booked amounts differ) and `invoice` of kind `undated` (no usable service dates: recognised on its invoice date and
listed; at or above the threshold it is for `fin query raise --items`). Each side names its register rows. The stub is
not recast. E863: the recast cannot run.

It proposes one `recast` adjustment per period for the difference (revenue effect = EBITDA effect, account
`revenue`, evidence `service_recast FY25 (recon #n)`). Running again replaces a stale proposal of its own (rejected,
"superseded by recast run #n") and never overrides an accepted or user-rejected one. Its own proposals are only those
with `recast_recon_id` set, which no command option sets. While G2 is not approved it replaces nothing (a replacement is
a rejection) and says so.

`fin recast contracts <co> [<file> --reading <csv>]` loads Claude's reading of contracts (counterparty token or name, invoice
number, start, end, value, billing terms, file and page, `read_by`; E864, E865) as evidence named beside an undated
line; it never drives the schedule. Vendor contracts and contract terms: [fdd.md](fdd.md#contracts-sampling-and-walkthroughs).

## Customer, product and sector analytics

Views on the latest engagement's loaded sales register lines by engagement period. Money is exact, shares are
fractions; core and pass-through are separate segments; retention, cohorts and price/volume/mix are core only and
annual only (never the stub).

- `customer_revenue` (revenue, share and rank per period, segment and customer), `customer_concentration` (top 1, 5,
  10, 20, 100 and 300), `customer_retention` (net, gross and logo retention against the previous annual period; expansion,
  contraction, lost, new), `customer_cohorts` (cohort = first annual period with positive core revenue; the first
  year includes every earlier customer, as no register before it is read), `sector_mix` (confirmed sector, else `unmapped`), `product_revenue`, `product_pvm` and
  `product_pvm_summary` (price, volume and mix of products with a quantity and rate: continuing, new, discontinued).
- Duplicate customers (SPEC-22 item 7): `fin customers duplicates <co>` compares the real names behind the tokens
  (case, punctuation and the legal-form words Pvt, Private, Ltd, Limited, LLP, Inc, Corp, Co, Company, PLC, LLC and
  The ignored; `fin.diligence.customer_merges.LEGAL_FORMS`) and the register's customer id, and proposes each customer
  that shares one with another to be merged into the earliest token of its cluster. Only tokens and the reason
  ("same name after normalising", "same customer id") are printed. `fin review ... --merges` (or the Mappings screen)
  is the user's decision (E880); a rejected pair is never proposed again. A confirmed merge maps the token to the kept
  one in every customer view (`customer_merge_map`, read by `sales_lines`), so
  concentration, retention, cohorts, the bridge and the profile count one customer; `sales_lines.filed_customer`
  keeps the token each line was filed under. A merge into a customer merged since follows the chain; rejecting a
  confirmed merge undoes that merge only, and a merge that would join a customer to itself is refused (E880). Until the user decides,
  `fin analytics` shows the concentration as if the waiting merges were confirmed beside it
  (`concentration_of(true, false)`, an inference) and counts the merges and groups waiting.
- Customer groups: `fin customers group <co> <file.json>` stores Claude's proposed parent per customer
  (`{customer, group, confidence, reason, source}`, from a contract or a disclosure); the name is masked at once
  (`GROUP-0001`), and a reason or source that names a masked name is refused (E880). `fin review ... --groups` is the
  user's decision. `group_concentration` is the concentration with the customers of a confirmed group counted as one;
  a customer with no group stands alone.
- `top_customer_trail`: each annual period's top core customers (the playbook rule `top_customers`, 10 by default) with their rank and revenue in every annual
  period, marked `new` (billed, not the year before) or `lapsed` (billed the year before, not this one); the first
  loaded year has no mark, as no earlier register is read.
- `customer_profile()` per annual period (core): customers and revenue by `size_bands` (a limit is the bottom of
  its band); tenure, the years billed among the loaded years up to the period ("billed every year" when all), with
  how many were billed in the first loaded year (their tenure may be longer); product lines per customer and the
  cross-sell share (two or more); revenue and customers by invoice location (blank is "not given"; a customer billed
  in two places counts in both). Each row has the customer and revenue share of the period. The concentration views,
  the trail and the profile carry each row's evidence class (`class`); the concentration with the waiting merges
  applied is `inference`.
- Customers are mapped like ledgers: a registers load adds them as pending, `fin map customers` lists them and stores
  Claude's sector proposals, `fin review ... --customers [--sector]` is the user's decision (E868).
- Revenue classes (SPEC-22 item 4): a registers load adds each product as pending; `fin map products` lists them and
  stores Claude's class proposals (`recurring`, `own_service`, `resale`, `hardware`, `one_time`, `incentive`);
  `fin review ... --products [--class]` is the user's decision (E877). `revenue_by_class` gives revenue, share and
  growth per class (growth is empty when the class had no revenue the year before); a proposed class counts but is
  flagged provisional, a product without one is `unmapped`.
- Non-customers: the user marks a register "customer" that is not one (a rebate or incentive booked as a sale) with
  `fin review confirm <co> <ids> --customers --non-customer` or "Not a customer" on the Mappings screen. Its lines
  form the `non_customer` segment and are left out of retention, cohorts, price/volume/mix and the customer count.
  Confirming a sector makes it a customer again.
- Retention bases (SPEC-22 item 3; `retention_bases()`, the same as the view `retention_by_basis`; `customer_retention`
  is its `customer` basis): net, gross
  and logo retention per basis: `customer`, `recurring` (products classed recurring; lines on a proposed class are
  counted as provisional), `customer_product`, `product_line` (one row per product) and `size_band` (customers
  banded by the previous year's revenue, else the current year's, with the playbook rule `size_bands`).
- `retention_bridge()`: per annual period, prior revenue, lost customers (and how much of their revenue
  was billed within `late_billing_months` after the year end; settled once the register reaches that date),
  contraction by cause (product dropped, volume at the prior average rate, price, unexplained where a line has no
  quantity, less product added), expansion, returning customers (billed in a loaded year before the previous one),
  new customers and current revenue.
- `run_rate()`: at each period end and the stub end, the annual run-rate of recurring core lines whose
  contract covers the date (amount × 365 / contract days); settled once the register's last invoice is
  `late_billing_months` past the date. With no product classed recurring, or no recurring line with contract dates,
  it is empty (not zero), with a note. Each date has an evidence class: `open` without contract dates, `inference`
  on a proposed class. These macros read the playbook rules `size_bands` and `late_billing_months` from `rule_values`
  themselves, so plain SQL gives what the CLI gives.
- Contraction by cause reads a product as priced only when every line of it has a quantity and a rate; otherwise
  its change is unexplained, never split by guess.
- Named margins (SPEC-22 item 5): every margin is named from one list (`fin.margins.NAMES`); revenue less materials
  is never called gross margin. `margin_by` gives, per year, segment and product line, sales, matched sales, their
  purchase cost, the transaction margin and its share of matched sales, and the coverage (empty, never 0, when no line
  matched). `margin_bridge` sets per period the transaction margin (core lines matched by Purchase Id), the ledger
  material margin (trial balance ledgers confirmed to revenue less those confirmed to cost of materials, purchases of
  stock-in-trade and the change in inventories), the gross margin as the statements define it (standalone revenue
  less those of the same three accounts the statements state; empty when they state neither cost of materials nor
  purchases of stock-in-trade; the metric `gross_margin` uses the same rule, macro `goods_cost`) and reported EBITDA,
  each with its source, its evidence class and, when an input is
  missing, a note and no figure.
- Half-years and the stub (SPEC-22 item 6): the sales lines are recognised by month under the engagement's
  `revenue_timing` (the recast's rule: a line with a usable service period under the rule, any other on its invoice
  date). `register_halves` adds them up per fiscal half of the annual periods (and a stub half that has ended) for
  core, pass-through and non-customer revenue and per class, with growth against the same half a year before, and an
  evidence class (`inference` on a proposed class). `halves_vs_year` sets the two halves of each annual period against
  the year's register revenue by invoice period per segment, with the difference (the timing under the rule), and
  `fin analytics` prints it.
  `stub_vs_prior` sets the stub's months against the same months of the prior year on the same rule, labelled
  unaudited management accounts and never annualised; when the loaded registers do not cover a prior month or a stub
  month it is "not comparable" with the months named, has no growth, and the side not covered has no figure (never 0).
- **One registry of analysis tables** (`fin.diligence.analysis_tables`, read by `fin.diligence.analyses`): each table's
  name, title, view or macro, basis, evidence column, the rules it reads and the outputs that show it (`fin analytics`,
  the reports' Analyses section, the databook, the Analyses screen; the health report's own subset). Every output
  prints each table with its basis and its rules with their value and source ("size_bands = ... (playbook P-004 ...)"),
  a figure not confirmed with its evidence class, a missing figure as `n/a` (never 0) and customers as tokens. A table
  is added in one place, the registry; a rule a table names must be a known rule (E710). `fin analytics` prints
  every table marked for it (the customer, product and sector tables, the named margins, the half-years and the stub,
  the fixed-asset tables) then the period-end revenue measures of the forensic tests; E869 when neither a sales
  register line nor a fixed-asset register is loaded. The concentration as if the waiting merges were confirmed shows
  only while a merge waits.

## Quality of earnings: working capital and the diligence report

- **Working capital accounts**: receivables, inventories, other current assets (with current loans and other financial
  assets), trade payables, other current liabilities (with other financial liabilities and short-term provisions).
  Cash, investments, borrowings, leases and tax are not in it.
- **Year end** (`nwc_year_end`, with each ledger in `nwc_year_end_lines`): one row per loaded trial balance of the
  latest engagement, the stub included (basis unaudited), balances as the statements show them, net = assets -
  liabilities, with the count of unmapped ledgers. A component with no ledger confirmed to its accounts is missing
  (NULL, never 0; a confirmed ledger with a nil balance is 0): the net is the sum of the known components and
  `missing_components` names the others, everywhere the net is shown.
- **Monthly** (`nwc_monthly`): a working capital ledger of a Ledger Vouchers period is included only when the previous
  period's trial balance is loaded ("no previous trial balance": an opening is never inferred) and its latest
  `gl_vs_tb` movement equals the trial balance; otherwise it is excluded with the reason. The value is opening plus
  cumulative movement at each month end, with the counts included and excluded. `nwc_series` joins year-end and
  month-end rows for the diligence dashboard page.
- **The diligence report** (`fin report <co> --diligence [--scope] [--render]`; E873 no engagement, E874 a bad
  reference, E602 a typed number): the first run writes `reports/<co>/<scope>/diligence_narrative.md`; the next lints it
  and renders `diligence.html|docx|pdf` and `diligence_data.json` (every value, the references, the gate states, the
  data hash). Narrative numbers are `{{figure:<name>:<period>}}` references (adjusted EBITDA and margins, other income,
  core and pass-through revenue, the walk, working capital and its components, the recast's revenue effect; an annual
  period or the stub). A net working capital reference without a component carries the same words as the table
  ("without inventories: no ledger"). Contents: basis and gate states; adjusted EBITDA with the bridge; adjustments, evidence and
  evidence status (proposed ones marked not applied); other income; revenue as core and project revenue; the recast; the
  EBITDA-to-cash walk; working capital (year end and monthly, with the ledgers left out); reconciliation summary and
  queries; collections and ageing; the Analyses section (the registry's tables, describe-only); the stub as unaudited management accounts; findings and
  unconfirmed mappings; a sources appendix. [development.md](development.md#the-diligence-report).
- **Quality of earnings checks** (`fin fdd checks <co> [--json]`, the FDD report's "Quality of earnings checks";
  SPEC-22 item 11; listed, no severity): receivables open more than `stale_receivable_years` (default 3) at each
  year end from the latest `bank_vs_invoices` run, beside the confirmed provision (unknown, never 0, without a
  provision ledger); a single income voucher at or above the query threshold that is more than half its ledger's year
  (one-off income); expense ledgers with a general name (sundry, miscellaneous, other, general) at or above the
  threshold; cash conversion (`ebitda_to_cash`) below `cash_conversion_note` (default 0.70); receivable, inventory
  and payable days ("not known" when missing). Each rule's value is shown with its source.

## Query export and answers

- `fin query export <co> [--brief]` writes the open engagement's approved queries to `exports/<company>/<run_id>/`:
  `queries.xlsx` (a Summary; a `Q<id>` sheet per issue with its lines and the count and value of each kind of
  difference; `S<n> <sheet>` copies of the cited source sheets from the archive with the lines' rows highlighted and the
  query named beside them) and `email.txt` (a draft covering email), or with `--brief` a one-to-two-page
  `query-<id>.docx` per issue. Each line's Compared cell names both sides of its reconciliation (for example "bank
  receipts vs sales invoices (Amount in Rs plus GST)"). With the gates off, the Summary sheet and the email say so.
- The export is the only reader of the real values in `mask_values`: tokens in the wording and lines become real names
  (a token with no real value is E861). fin prints only the paths, and the database does not change: the user sends the
  files, then runs `fin query sent`.
- `fin query answer <co> <id> --file reply [--text ...]` archives the reply like a source, inside the transaction that
  marks the query answered, so a refused answer (E805) leaves no file. A .txt, .eml or .md reply is the answer unless
  `--text` is given; any other file needs `--text` (E860). Errors E858-E862.
- A query's amount, its lines and the export are in rupees, a foreign-currency line at its rupee value.
- One rule for a query's amount, whatever raised it: the amount at issue without its sign. A query on one figure (a
  finding, a `tb_vs_statements` line, a reference figure, a manual query) stores that difference without its sign; a
  query on several lines (`--items`, forensic flags) stores their differences added up without their signs. The
  question and the lines keep their signs.

## Payroll

`fin ingest <co> <file> --kind payroll` reads a payroll snapshot, one row per employee (the profile's period pattern
reads the snapshot date, "Employee Master as on 31-Mar-2025"). The date must fall in an annual period of the engagement
(basis `audited`) or the stub (`unaudited`), else E808; a later file for the same period supersedes it. Each row keeps
the employee name and code as tokens, designation, department, vertical, sub-vertical, joining and resign date, gross
salary and CTC (annual rupees rounded half up to the paisa like every figure; a blank cell is NULL; no month column). A
row with no name or code, or a bad date, is E821, and so is a file with no employee row below the header (only a
header or Total rows); an amount that is not a number is E204; rows named Total are skipped. `payroll_vs_gl` never
reads an empty snapshot as a payroll of 0: with no employee row the line is `not_reconciled`.

fin cannot know the unit, so it warns when the median gross salary or CTC is under the playbook rule
`payroll_monthly_below` (Rs 1,50,000 by default; the warning names the rule and its source), at load, in
`confirm-unit` and in G1. `fin payroll confirm-unit <co> <file> --annual|--monthly` records the user's answer (one per
file, replaced by a later answer; E820 with no loaded payroll file). G1 has one line per loaded payroll file: it passes
on `annual` and fails when unconfirmed or `monthly`; fin never converts amounts.

`fin payroll headcount <co>` (Engagement screen, "Headcount"; SPEC-22 item 15) reads the views in `headcount.sql`:
per snapshot date, the employees not resigned by then (`headcount`), in total and by the function playbook rule
`headcount_function` names (department or vertical; a blank one is "(not stated)"), beside the stated headcount
management figures; the ten highest CTCs on roll as tokens with designation and department and their share of the
snapshot's CTC, NULL when any CTC is blank (`top_earners`; each CTC shown with the snapshot's confirmed unit, or "unit
not confirmed"); and `attrition`, leavers over average headcount. Leavers
are the employees with a resign date in the period plus those on roll in the snapshot of the period before (dated
within 31 days before the period starts) who are not on roll now; the opening headcount comes from that snapshot, else
from the joining and resign dates. With no listed leaver and no earlier snapshot, or a blank joining date, attrition is
not derivable and says why (the leavers are then blank, never 0). A snapshot with nobody on roll shows a headcount of
0. E840 when no payroll file is loaded.

## Bank statements

`fin ingest <co> <file> --kind bank [--profile]` loads one Excel or PDF statement for the open engagement. Profiles
(`bank_icici`, `bank_sbi`, `bank_axis`) give the table's columns, the bank, a default currency and header patterns for
the account, currency, opening and closing balance; INR and USD accounts read alike, money in the account's own
currency. Each statement keeps bank, account, currency, period, opening and closing balance with where each came from,
totals, whether it ties, the reader and the parse; each line keeps sheet or page, row, date, remarks and reference as
filed, debit, credit and balance.

- A PDF is read once by the chosen `[pdf] parser`; its tables and text are saved as
  `cache/bank/<company>/<sha256>.json` (account numbers as tokens) and the profile reads the saved parse (a table with
  the profile's header starts the transactions, a headerless table of the same width continues them). Ingesting the
  same bytes again, or after a failed load, never calls the parser. A saved parse holding a token the company does not
  know is E818. `fin delete` removes the folder. LlamaParse's key and failures are E206.
- **The account number is masked**: stored once in `mask_values`, and statements, lines, findings, output, logs, saved
  parses, exports and reports carry `ACCT-0001`; the same number gets the same token in every file, so one account's
  statements still chain. A known account number in remarks or reference (a transfer between the company's own
  accounts) is its token too, also in lines loaded earlier. A statement no profile reads (E807) lists its title lines
  with every run of nine or more digits shown as "[number not shown]". A source file name that contains a stored
  account number is printed with its token in every report, export and flag list (owner, 2026-11-30), the query
  export included. Only `fin query export` writes the real number, in its lines and wording; the original file, the
  PDF and its evidence crops show it as filed.
- The period is the engagement period (or stub) holding all the statement's dates (E808 across a year end). Bank files
  are never superseded (the same bytes again in the same engagement are E105).
- A statement whose opening + credits - debits is not its closing balance is a finding (`bank_tie`, rows kept as
  filed); after every load, overlaps and gaps between one account's statements are findings (`bank_overlap`,
  `bank_balance_gap`). G1 needs every bank parse to tie (a `bank_tie` finding the user accepted counts); overlaps and
  gaps are listed, not blocking. E816-E818.

## Bank matching

`fin reconcile <co> bank_vs_invoices [--period]` matches bank credits (receipts) with sales invoices in fixed passes:

1. `reference`: the invoice number in the receipt's reference or remarks (receipts and invoices naming each other form
   one group; the amounts need not agree);
2. `party_amount_date`: same customer and amount, dates at most `[diligence] match_window_days` (default 60) apart,
   closest first;
3. `amount_date`: same amount within the window when neither side has another candidate and the customers do not
   disagree;
4. `confirmed`: a match Claude proposed (`fin reconcile <co> match --propose <file.json>`) and the user confirmed
   (`fin review ... --matches`).

Amounts are compared in the receipt's currency: an INR receipt with the invoice's Amount in Rs plus its GST (a
foreign-currency invoice too), a USD receipt only with an invoice in USD, by its own amount. The GST is the sales
line's IGST, CGST, SGST and Cess, read when the registers workbook has those columns (profile
`billing_registers_gst`); a line whose invoice has no GST in the register is compared on Amount in Rs alone and its
note says "compared before GST", and the result counts such lines (owner decision 9, 2026-11-30; no TDS allowance). An
unmatched INR invoice is shown at Amount in Rs plus its GST. There is one run per period with a bank statement: receipts in their statement's period,
invoices in their date's period, a matched group in its receipts' period; `as_of` is the period end. Each item names the
bank lines and invoices behind it.

- Lines at or above the threshold in rupees (`difference`, `left_only`, `right_only`, and a foreign line with no rupee
  value) need a query (levels `match`, `receipt`, `invoice`).
- An `fx` line compares the receipt's booked rupees (found on the customer's ledger in the Ledger Vouchers within
  `fx_window_days`, default 7, of the bank date at a rate within 10% of the invoice's; else the note `no booked value`
  naming the vouchers set aside) with the invoice's Amount in Rs; it is listed, never queried.
- An unmatched invoice not past `invoice_due_days` at the period end is `not_yet_due`, listed.
- `customer_collections`: per period and customer, at the period end, all at Amount in Rs (before GST): invoiced
  (invoices dated in the period, equal to the register total for the period), received (dated in the period and
  matched in full by a receipt on or before the period end), partly paid (in the period, in a group whose receipts
  differ from them), open (every invoice dated up to the period end and not paid by it, earlier periods' included),
  collection days (received invoices only) and the overdue ageing of the open invoices at the period end.

`fin reconcile <co> bank_vs_tb` compares the INR statements ending on a period's last day with the trial balance's cash
and bank ledgers. With no ledger of the trial balance confirmed to cash or bank the books side is unknown: the line is
`not_reconciled`, with no difference and no query. G2 requires both.

**Credit terms belong to the engagement**: `invoice_due_days` defaults to 90; `fin engagement open --due-days N` sets
another for one engagement and `fin engagement terms <co> --due-days N` changes the open one's (E846 outside 0 to 3650
days). `fin engagement status` and the Gates screen show them. The engagement copies `match_window_days`,
`fx_window_days`, `invoice_due_days` and `fiscal_start_month` from `config.toml` when it opens; a data folder whose
`config.toml` was written before keeps the value written there. Each bank_vs_invoices run stores the due days in its
input hash, so a change makes the run stale and G2 reopens until it runs again. E854-E855.

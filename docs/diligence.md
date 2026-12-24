# Diligence

How fin behaves in a diligence engagement (D1-D9). Reference documents, rebuilt statements and the differences list:
[differences.md](differences.md); forensic tests: [forensic.md](forensic.md). The rules and concepts (queried never fixed, gates, drafted never sent, masking, the threshold, the
stub, pass-through) and the gate table are in [product.md](product.md#diligence); financial due diligence (F1-F8) is in
[fdd.md](fdd.md); commands in [commands.md](commands.md); the tables in [development.md](development.md#data-model).

Every diligence command that changes data first backs up the company database to `backups/<run_id>/`, and every row
added and status change is appended to `diligence_events`. The diligence, FDD, forensic, source-file, reconciliation
and mapping tables are refused by `fin sql --write` (E806; nothing runs and the refusal is logged in `queries`).

## Engagement, queries and adjustments

- An engagement holds the annual periods in scope and an optional stub; at most one is open. Its query threshold
  (`query_threshold`, default 100000.00 rupees), credit terms (`invoice_due_days`, 90), bank matching windows
  (`match_window_days` 60, never less than the credit terms; `fx_window_days` 7) and the categories an adjustment may have (`adjustment_categories`)
  are playbook rules ([product.md](product.md)); `fin engagement status` shows the threshold and the credit terms with
  their source.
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
  the rule `adjustment_categories`: a revenue effect, a cost effect and the EBITDA effect `amount`, which must equal revenue
  effect minus cost effect; optionally a dictionary account, and `from_account` with `moved_amount` for a
  reclassification between cost accounts; and evidence (a query, a finding or a source reference). It goes proposed,
  then accepted or rejected; an accepted one the user withdraws (`fin adjust withdraw --reason`) is rejected with that
  reason and leaves adjusted EBITDA. An invalid adjustment is E804.
- A reclassification with revenue and cost effects of the same size has no EBITDA effect and changes the margin on
  adjusted revenue; one between two cost accounts has no effect on any total.
- **Walk sheet** (`fin adjust import <co> <file> [--sheet]`): one proposed adjustment per row
  of a .csv, .xlsx or .xlsm (the first sheet unless `--sheet`). The first filled row is the header: `Period`, `Scope`,
  `Category`, `View` (investor, seller or both), `Description`, `Revenue effect` and/or `Cost effect` (at least one column, and a value in each row),
  optionally `Account` and `Source reference` (any case; `_` reads as a space). Each adjustment's evidence is the file
  and the row's description cell (`walk.xlsx Walk!G5`), then the source reference. Every row is checked as
  `fin adjust propose` checks it before any is added: one bad row, an unknown column, a missing sheet, or a sheet
  already imported into the engagement (a row's evidence is already an adjustment not rejected) is E847, naming the
  row, column or sheet, and nothing is imported. The file is archived like an ingested document.

Views, on the latest engagement (open or closed) and its annual periods, also in `fin sql`:

- `adjusted_ebitda`: reported EBITDA (exactly the `ebitda` metric) plus accepted adjustments, proposed ones summed
  beside it and not applied, once per view (both views; the investor's and the seller's, each with the ones in both),
  never across views; adjusted revenue, the accepted revenue and cost effects, and margins (the adjusted margin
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
  the display unit (JSON in rupees), naming those with nothing filed in one line; E803 when the company has no engagement.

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
approved. `fin gate status` says which input changed; it prints the checks that fail and counts those that pass
(`--full` lists them). A command whose gate is not approved refuses (E801, exit 3),
checked in the same transaction as its change.

**Gates off for a test data folder** (owner, 2026-11-29): `config.toml [diligence] gates = "off"` lets every command that
needs an approved gate run without one (`fin adjust accept|reject|withdraw`, `fin recast run`,
`fin engagement close`). The default, and a file without the
key, is `"on"`; any other value is E002. The checklists, states and reopen rules are computed as before,
`fin gate approve` works as before (E802 included), and nothing is recorded as approved by the setting, so turning it
back on refuses again whatever the user did not approve. While it is off, `fin gate status`, `fin engagement status`,
the deal page, the report (above the gate table),
`fin doctor` (a warning on its config line) and the eval bundle's doctor summary each carry one line saying so. Use it only in a throwaway data folder.

- **G1 Ingestion**: every annual period in scope has mapped figures in `current_facts`, no held documents, no mapping
  items waiting. Stated figures are listed for the user and do not fail it, but a stated figure alone does not cover a
  period. Inputs: every `current_facts` value by account, period and scope, and the stated figures. With source files,
  also the trial balance checks ([below](#ledger-mapping-and-the-trial-balance-checks)), the payroll unit confirmed and
  the bank parses tied.
- **G2 Reconciliation**: no query in draft, and every reconciliation whose inputs are loaded ran on current data with
  each line at or above the threshold in a query ([below](#reconciliations)): the registers and the trial balance
  against the Ledger Vouchers, the bank lines against the bank ledger, the registers against the reported figures. The
  smaller differences of each are added up in one more line, which needs one query when those of a side (more, or only,
  in the first source or in the second), without their signs, or their net reach the threshold.
  It does not wait for `bank_vs_invoices`, a list to read. It says plainly when nothing was reconciled, or when bank lines had no bank ledger to be compared with. A line the user can explain needs no
  accountant: raise it, approve it, and `fin query answer` records the user's explanation without the query being
  sent. Inputs: each query's id, wording and whether it is a draft, and what each latest run compared with the lines
  that need a query, so a new or edited query or changed data reopens it, while running again on unchanged data, or
  sending, answering or closing a query, does not (G1 and G3 likewise). Unlocks `fin adjust accept|reject|withdraw`.
- **G3 Recast**: once a sales register is loaded, for every annual period the recast ran on current data, every
  invoice at or above the threshold that needs service dates and has none is in a query, and the period's recast
  difference has a proposed or decided `recast` adjustment. No dates are needed when the register has none at all,
  under the rule `revenue_timing` = `invoice_date`, or for goods: a product whose confirmed class (`fin map products`)
  is not recurring and is resale, hardware or an incentive. One line gives their count and value. Unlocks
  `fin engagement close`.

There is no adjustments gate (owner decision, 2026-11-30). What it checked is the engagement's **open items**, a list
that never blocks a command, shown by `fin engagement status` and on the deal page: proposed adjustments; accepted adjustments whose evidence is withdrawn (no source
reference, and the query withdrawn or holding a line a later run changed, or the finding resolved or superseded; they still apply); proposed net debt items,
net debt classes, tax classes and related-party links; draft FDD findings. `fin adjust accept` still refuses an
adjustment without live evidence (a source reference, a query not withdrawn whose lines are current, or a finding open or accepted) (E805).
A `--source` (and an FDD finding's `--evidence`) that is not a loaded file with that sheet and cell keeps the words
"(as typed, not checked)". Each accepted adjustment's evidence status, live, withdrawn or not checked, shows in `fin engagement bridge`, on the deal page's Bridge tab
and in the report's adjustments table.

`fin engagement close` needs G3, except an engagement with no queries and no adjustments, which closes without its
gates. Open items do not stop it. With the gates off, close says so. Once the latest engagement is closed, confirming or rejecting a ledger mapping, net debt class or tax class
refuses (E803) until a new engagement is opened; a company with no engagement decides them freely.

## Source files

`fin ingest <co> <file> --kind trial_balance|ledger_vouchers|registers|payroll|bank [--profile <name>]` loads one
Tally export, registers workbook, payroll workbook or bank statement (one file, no `--force` or `--reading`) for the
open engagement (E803 without one). Each row keeps its file and sheet + row. One transaction per file; a later file of
the same kind and period supersedes the earlier one and its findings, but registers and bank statements add up
([overlap](#files-that-add-up)); the same file again in the same engagement is
E105, even when superseded (the message then says to save it as a new file and load that). Source files belong to the
engagement they were loaded into and do not carry over: a new engagement loads them again (the same file is allowed),
and states a payroll file's unit again; `fin ingest <co>` does so for the files of its folders. Ledger mappings are the company's and carry over. `fin reconcile` in a new
engagement with no source files while an earlier one has some says so (E840). A duplicate, layout or period error
stops the command and loads nothing. What the company filed is never refused row by row: a row with no key field fin
can read (an invoice number, an employee code, an asset id, a ledger amount) is left out, a cell fin cannot read is
stored blank, an ambiguous date is read with the profile's first format, a unit line against the profile's unit wins,
and an export with no unit loads as printed; each is a finding on the file (`not_read`, with the sheet!row and the
cells as filed; only the sheet!row for a kind with masked fields). A file with an open `not_read` finding, or a
`period_conflict` finding (E411: the year it states overlaps one defined differently or would move a period loaded
rows are in, [product.md](product.md#financial-years)), is held (`source_files.status = 'held'`): out of every
view and check, and superseding nothing, until the user accepts the findings (`fin findings accept` releases it and
runs its checks against the other loaded files) or loads it again (`--unit` for its unit). A bank balance fin derived is not checked for a tie until the user accepts that finding,
which records the statement as tying (its balance stays marked `derived`).

Every load names the headers the profile does not map ("columns not mapped (not stored)") and the sheets with no
matching header. A cover sheet, a header split over merged cells, a header repeated on a printed page, `.xls` files and a
`.csv` or tab-separated text file are read like any other. Dates Excel read as month first are a finding that holds the
file (`dates_swapped`: every real date of a column has a day of 12 or less and every date left as text one above 12);
once the user agrees, `--swap-dates` loads it again with day and month swapped on those cells.

#### Files that add up

Several registers files or bank statements count together (one per year, one per part, one per account). A file that
has a loaded one's data again is held with a `source_overlap` finding: for registers, invoices of the same number and
part where the two files' dates run into each other; for a bank account, the same transactions (date, amounts and
balance). The user says which: it replaces the loaded file (`fin document delete-source` that file; the held one then
loads), both count (`fin findings accept`), or it is not needed (`fin document delete-source` the held one). A held
copy whose data the new file covers is superseded without asking.

- **Column profiles** read each export's headers; none that fits is E807: fin drafts one (`fin profile propose`),
  the user confirms it, and the file is loaded again ([product.md](product.md#column-profiles)). Meanwhile a trial
  balance, Ledger Vouchers, fixed-asset register or stock summary loads as plain tables with a `no_profile` finding
  (the kinds with masked fields stay E807 for a file named with its kind; a folder stores them as plain tables, which
  make no new token: a name is as filed until the file loads as its kind).
- **Trial balance and Ledger Vouchers**: the period comes from the export's header lines and must be one full fiscal
  year of the engagement (E808); basis `audited`. A Tally trial balance is read with its Debit and Credit columns, or from one
  Closing Balance column whose Dr or Cr is in the text, the number format or a Dr/Cr column. Group and sub-group
  columns give each ledger's groups. One with the ledgers and balances of another trial balance of the engagement
  says so, naming it (a copy filed under another year). One with no group rows or columns, or a Closing Balance column that marks no figure Cr, has a `not_read` finding. A trial balance with group rows only loads its groups with a finding
  (ask for the Detailed export). A group whose net closing balance is not the net of its ledgers is a finding (`tb_group_sum`), rows kept as
  filed; ledgers printed last in a group whose sum is exactly what the group's total leaves out sit in the group above
  it, and a group with a balance and no ledger under it is one line of its name (neither is a finding). Opening
  balances are stored when the export has them. Ledger Vouchers loaded before their period's trial balance load unchecked, and say so (`fin reconcile`
  compares them once it is loaded); every ledger block is kept, even with no voucher lines; an undated row with amounts that the
  profile does not skip is a finding (a date in another format is never dropped silently). A flat export with a Ledger
  column, and a Day Book that shows both sides of its vouchers, load as voucher lines: particulars are the one ledger
  on the other side, blank when there are several, and a ledger with no movement has no line (G1 asks for it only when the trial balance files no opening equal to its closing).
  A Day Book that shows one side loads nothing, with one finding asking for the Ledger Vouchers. The outcome lists the trial balance ledgers missing from the Ledger Vouchers and the reverse. A ledger
  block whose printed closing balance is not its printed opening plus its vouchers (debit - credit) is a finding
  (`ledger_block_sum`), rows kept as filed; only the rows the profile names `opening` and `closing` are read for it.
- **Registers**: a billing-system workbook with sales sheets, purchase sheets or both (one per year, say), found by
  header whatever the sheet names. The load prints each sheet's total beside its own Total row, and the totals by
  invoice year. A Total row that differs, or an Amount in Rs that is not Amount x Currency Rate, is a finding
  (`register_total`). An amount marked Dr or Cr is left out as a finding: which side is a reversal is not stated. Each invoice line is a row with ids, Amount in Rs before GST and the other columns as filed. The register has
  no period header: its period names the fiscal years of its first and last invoice date, basis is `unaudited` when any
  date is in the stub (the load says the file is the stub, or that it reaches into the stub), lines outside the
  engagement are loaded and counted. An invoice (sales: by number; purchases: by vendor and number; within a fiscal
  year) that looks entered twice is one finding (`register_duplicate_invoice`, the repeated lines' amount as the
  difference), all rows kept: the same line again, or its number under another date or customer. An invoice of several
  different lines is not one; a query raised
  from it is E881 when its period is not a year or the stub of the open engagement. A row that is not an invoice line
  is a finding.
- **Fixed-asset register** (`--kind fixed_assets`): one row per asset (asset id, description, class, date put to use,
  opening cost, additions, disposals, the year's depreciation, accumulated depreciation, rate, useful life), period
  from the header (E808); a row with no asset id or class is a finding; a blank amount stays empty. A
  class whose rate or useful life changed from the previous register is a finding (`fa_rate_change`). `fa_additions`
  sets the register's additions beside the cash flow's capex and the fixed-asset ledgers; `fa_depreciation` gives
  gross block, additions, depreciation, capex to depreciation and fully depreciated assets. A missing side has a note,
  never 0.
- **Stock register** (`--kind stock`): [product.md](product.md#operating-figures-stock-and-reference-packs).
- **Hygiene checks** (they flag, never repair): a register date outside the engagement that falls inside it with day
  and month swapped is `register_date_swap` (not a date on the 1st to 12th of a month that was billed later in that
  month or the month before); Ledger Vouchers ending more than `books_end_days` (default 31) before the
  period end are `books_cut_short`; a trial balance whose debits and credits do not net, or with no profit and loss
  ledger, is `tb_unbalanced`. The rows load as filed.
- **Payroll** and **bank statements**: [below](#payroll) and [below](#bank-statements).

### Masking

Only the client's fields are tokens: the registers' customer, vendor, handler and submitted-by and the orderbook's
customer (`CUST-0001`, `VEND-0001`, `USER-0001`), payroll's employee name and code (`EMP-0001`, `ECODE-0001`) and a bank
account number (`ACCT-0001`), and the parent group Claude proposes for a customer (`GROUP-0001`, its own kind: it
never shares a token with a name of another kind). The same value keeps its first token in every file, whatever kind it is found as later.
The trial balance and Ledger Vouchers (ledgers, party ledgers, particulars), bank remarks and references, the other
register columns and all free text (contract terms, FDD text, query answers, reasons stored with proposals) are
stored as filed or written. A plain table makes no new token, but a cell or header that is a value
masked elsewhere is stored as its token, and a known account number in its text as its token.

Party matching: a ledger, a Ledger Vouchers particulars or a bank line that names a register customer or vendor is
matched to its token through `mask_values` (case and spaces ignored; in bank text as whole words; a name first masked
as an employee or user is a party when its token is on a loaded register, orderbook or GSTR-2B line). The register vs
ledger and bank reconciliations and the view `related_party_matches` use it. `fin sql` cannot read `mask_values`
(E810; [product.md](product.md#questions-fin-sql-and-saved-metrics)).

An account number inside a ledger's name ("ICICI Bank A/c 987600123456") is stored as filed and printed as its token:
the number gets its token when a trial balance or Ledger Vouchers with a bank or account ledger loads, or when a bank
file with the number in its name is scanned or loaded, and everything fin prints, reports, exports and publishes
shows it. Claude names such a ledger in a proposal as it was shown; in `fin sql`, filter with `LIKE 'ICICI Bank%'`.

## Pass-through and the revenue split

`fin engagement passthrough` sets the user's list of pass-through customers (setting replaces the list; E845 for a
token not on a loaded sales register); with no options it shows the list and the split. The views are company-level
(registers have no scope), on the latest engagement's loaded registers, by the engagement period of the invoice date
(NULL outside it):

- `sales_lines`: every sales line of those registers with the merged customer (`customer`; `filed_customer` keeps the
  token it was filed under), the segment (`core`, `passthrough`, `non_customer`: a line is pass-through when its token
  or the customer it is merged into is on the list), the product class with `provisional` for a proposed one, `annual`
  (an annual period, not the stub), `product_line` as filed (when the register's profile maps one) and `basis` (`audited` only when a loaded document of the year is audited). Every
  register view below reads it, so all count one customer in one segment.
- `revenue_split`: per annual period and the stub, sales revenue, core, pass-through and non-customer revenue (core
  leaves both out, as the customer views do), the pass-through lines
  whose Purchase Id is in the purchase register and those with no purchase line (`fin` does not say why: a service, or a
  cost not booked), `linked_purchase_cost` (the purchase lines of those
  Purchase Ids, each counted once), and `core_revenue_growth` on core revenue against the previous annual period in
  scope (NULL for the stub and the first period).
- `passthrough_lines`: each pass-through sales line (merged customer) with the purchase its Purchase Id points to, with both sources.

Claude proposes the `normalisation` adjustment (revenue effect minus the pass-through revenue, cost effect minus the
linked purchase cost); the user accepts it.

## Ledger mapping and the trial balance checks

- A trial balance load adds its new ledgers as pending. `fin map ledgers <co>` lists them by Tally group; with a JSON file
  (a proposal per ledger, or one for every waiting ledger of a `group`) it stores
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
  draft from an earlier run with the same account and difference is kept); lines below are listed. Two lines that cancel each other (the current part
  of a loan) share one query, which also says what 12 months of the year's regular loan instalments come to. A draft whose line is not in the new run is listed as stale; fin never withdraws it. Without `--period` it runs each annual period with
  a loaded trial balance and statement figures (E840 when none has them). E812: a period not annual, no trial
  balance or no statement figures.
- **The stub** (`fin engagement open ... --stub FY27-H1`; `FY27-YTD-AUG` when it is no quarter, half or nine
  months; `FY27-YTD-SEP` is stored as `FY27-H1`, the name its statements load under): the year to date of the fiscal year after the last
  period (a bad stub is E808). Its exports load with basis `unaudited`; the view `stub_figures` rolls its trial balance
  up by confirmed mapping, labelled "unaudited management accounts", never annualised. A command that takes
  `--period` (`fin query raise`, `fin engagement bridge`, `fin forensic run`) takes the stub's name too (the bridge has
  no stub rows: adjustments are per annual period).
- **G1's trial balance checks**, once the engagement has a source file or a stub: a trial balance and Ledger Vouchers
  per period and the stub, or the user's words that the company has no such file
  ([product.md](product.md#diligence)); every trial balance ledger in its Ledger Vouchers (a ledger block, even with no
  voucher lines), but for one whose filed opening equals its closing (no net movement); every ledger mapped; each annual period's latest
  `tb_vs_statements` on current data with every line at or above the threshold in a query; the stub marked unaudited.
  The source files, the files not available, ledger mappings and latest reconciliations are G1 inputs.

## Reconciliations

`fin reconcile <co> [name] [--period]` runs one reconciliation, or with no name every one whose inputs are loaded, for
the annual periods and the stub. The company database is backed up to `backups/<run_id>/` once, before the first
reconciliation, so the backup is the database as it was before the command. Each reconciliation and saved check is
stored in its own transaction: one that is refused leaves the others stored. Each run stores the hash of what it compared, and its lines (by level and key) are
`matched`, `difference`, `left_only`, `right_only`, `unmapped`, `fx`, `gst` or `tds` (bank_vs_invoices) or `not_reconciled`, with `needs_query` when at or
above the threshold. A line is `matched` only when both sides are there and equal: a zero on one side only is
`left_only` or `right_only`. In the GST reconciliations a month with no entries in the books or register booked 0, so
a return month of 0 with nothing booked is `matched`. A `not_reconciled` line, or one with neither side, has no
difference (stored empty, shown n/a, never counted as 0); a line with no rupee value is listed, never queried.

- `sales_register_vs_gl`, `purchase_register_vs_gl`: register Amount in Rs against the Ledger Vouchers entries of the
  ledgers confirmed to revenue, or to purchases of stock-in-trade and cost of materials; month, party and invoice
  lines; a foreign-currency invoice differing only by rate, within the rule `price_band`, is an `fx` line (not
  confirmed, and queried at or above the threshold). A voucher is one type, number and date. An invoice meets it by its
  number, by the voucher's reference (the invoice number or the register's own purchase or bill id), or by the same
  party and amount at most `match_window_days` away; a voucher whose narration prints a range of invoices, or that
  equals the party's invoices of its day, is compared with their sum. A ledger is a register party by its name or the
  register's code at its end ("Orchid [C1001]"). An invoice booked on another account's ledger (scrap in other income,
  job work in other expenses, a machine in fixed assets) is compared there, and one listed `account` line gives the
  register against its own ledgers alone. Of more than 200 lines on one side only, those below the
  threshold are one `total` line, which needs a query when a side's amounts, added up without their signs, reach the threshold.
- `gl_vs_tb`: Ledger Vouchers movement against the trial balance, per ledger: closing less the opening balance it files
  (openings that are not the prior trial balance's closings are one listed line). When it files none, a balance sheet
  ledger starts from the prior trial balance, else from the one opening the Ledger Vouchers print for it, else it is
  `not_reconciled` and says so; the other equity ledgers are then `not_reconciled` too without a prior trial balance, as
  the prior period's profit closed into them is not known.
- `bank_vs_ledger`: [below](#bank-lines-and-the-bank-ledger).
- `sales_register_vs_statements`, `purchase_register_vs_statements`: one line per annual period, the register's Amount in
  Rs by invoice date against the reported revenue, or against purchases of stock-in-trade and cost of materials with the
  change in raw material stock since the year just before added back (materials without both
  years' stock are `not_reconciled`, both figures shown).
  The note says what is not in the comparison (credit notes, other operating income, unbilled or deferred revenue); fin
  works out none of it. When a few trial balance ledgers alone make up the sales difference to the rupee (scrap in other
  income that the register holds, less incentives, accruals or claims in revenue that it does not), each is a
  `cause` line named in the note as inferred, for the user to check: the difference stays and is queried as any other. Where
  the register is above the reported figure, `cause` lines list what could explain it and is
  no larger than the difference: an invoice repeated for the same customer, product, quantity and amount within 7 days,
  bills booked after the year, and a vendor with no ledger in the trial balance or no GST on any line (an internal
  allocation). They are for the user to check: never queried, nothing taken out.
- `payroll_vs_gl`: the payroll file's pay for the period against the employee expense ledgers it can hold: gross pay
  against the salary ledgers, CTC against all of them, directors' pay only when the file lists a director. The note
  names the ledgers left out (provident fund, bonus, gratuity, overtime) with their amounts. An employee with a blank CTC (or gross, when that is the measure) makes the payroll figure
  unknown, so the line is `not_reconciled` naming the rows, never compared as 0.
- `sales_vs_purchases` (not a G2 input): every core sales line of the period against the purchases
  it resold (view `sales_purchase_match`), matched by Purchase Id, else by the sales invoice the purchase line names
  (its mapped `reference`; view `register_links`): the invoice's lines of the same product when every purchase naming it
  has one, else all of them, never an own service's; a number with no letter needs the same product, and an invoice
  number two customers or two years share is not used. A purchase (the lines of one link added up) is
  counted once; on several sales lines it is shared over them in proportion to their Amount in Rs, each share rounded
  once on the running total so the shares add up to the purchase, and each line names its share. Lines: `coverage`
  "matched sales" (core sales against matched sales; the note gives the coverage and the transaction margin) and
  "no purchase: <class>" per revenue class (own services expect none; a product with no class is not known);
  `match` per matched sales line (left sales, right its purchase cost, the difference is its transaction margin;
  never queried); `invoice` per resale or hardware invoice with no purchase (no Purchase Id, or one on no purchase
  line, and no purchase names it), `left_only`, for `fin query raise --items` at or above the threshold. E840 without a purchase register or a
  core sales line in the period. A period with no Purchase Id and no purchase naming its invoices (a manufacturer's) has one line, "not
  tested".
- The bank, recast, walkthrough, cut-off, orderbook, GST and related-party reconciliations are described with their
  sources below and in [fdd.md](fdd.md).

fin drafts no query for these (only `tb_vs_statements` drafts its own): `fin query raise <co> --items 12,13 --question
"..."` makes one draft from lines of one period (E841, E842), `--recon <name> --period <P> [--party <token>]` from all
of a reconciliation's, or one party's, still to decide; a rerun keeps a query on a line whose level, key, kind and
amounts are unchanged, and the new line takes the earlier one's place in the query, so the export counts it once. A
line that changed stays in its query as the earlier run had it: the rerun lists each such query with the line now in
its place ("query #5 (approved) holds [item #597] invoice INV-1 of an earlier run, which changed: then ...; now ..."),
fin withdraws nothing, and `fin query export` refuses while an approved query holds one (E862).
`fin query withdraw <co> --stale --reason ...` withdraws every draft and approved query that holds such a line in one
step, when the user says so; then raise the current lines again.

`fin reconcile <co>` without a name prints one line per run and the largest lines that need a query; a run's own lines
are printed with its name. Beside its counts each named result shows its totals: over the detail lines in rupees, each side's amounts and the
differences added without their signs, and the differences as a percentage of the larger side ("within 0.7% of the
larger side"; owner decision 12b, 2026-11-30). The line that adds up the smaller differences is not added again. A line
that compares nothing (a figure is missing) is not added as 0: it
is left out of the totals and the result says how many lines it left out. It is computed, never typed, and changes
nothing that is queried. G2 requires every reconciliation whose inputs are loaded to have run on current data with every
`needs_query` line in a query (E840: an input missing or a ledger not mapped).

## Service-period recast

`fin recast run <co> [--period FY25]` recognises each sales register line's Amount in Rs (before GST) under the
playbook rule `revenue_timing`, named with its value and source in each
period line's note, the run's output, the adjustment and the reports. A change of the rule makes the run stale.

- `service_days` (fin's default) spreads the amount over its service start and end dates by service day.
- `annual_slices` cuts the service period into contract years from its start; each year's share (by its days) is
  recognised in one month: the first year in the month billed, each later year in the month it starts, never before
  the line is billed. A line of a year or less is one slice, recognised when billed.

Each month's share is rounded once, half up, on the running total so the months
add to the amount (the cut-off's before-year-end part and the backlog round the same way). The months a period holds
come from the company's years (`fiscal_periods`, docs/product.md "Financial years"). It compares each annual period's recast with the register by invoice date,
as the reconciliation `service_recast` with levels `period` (left recast, right booked, the difference is the revenue
effect; with no line dated in the period, booked is missing, not 0), `month`, `schedule` (per invoice whose recast and
booked amounts differ) and `invoice` of kind `undated` (no usable service dates: recognised on its invoice date and
listed; at or above the threshold it needs a query), and `coverage` for the lines that need no dates. Each side names its register rows. The stub is
not recast. E863: the recast cannot run. When no sales line has service dates (goods sold on delivery) the result is
one line saying there is nothing to recast, with nothing to query or adjust.

It proposes one `recast` adjustment per period for the difference (account `revenue`, evidence
`service_recast FY25 (recon #n)`): the revenue effect, as cost effect the matched purchase cost
(`sales_purchase_match`) of the same lines spread over the same dates (level `cost`), and the EBITDA effect, revenue
less cost. Its description says what it cannot know: the share of the revenue moved with no matched purchase, for
which no cost moves (when more than 5% of it is not confirmed as an own service, the amount is said and the adjustment is
not ready to accept: E805 until the purchases are loaded or the products classed and the recast runs again, or the user
rejects it); in the register's first year, that revenue billed the year before is missing, so the reduction is
overstated (`fin requests list` asks for that year's register: load it and run again); and a register more than 1%
from the reported revenue, as the adjustment applies to reported EBITDA. Running again replaces a stale proposal of its own (rejected,
"superseded by recast run #n") and never overrides an accepted or user-rejected one. While G2 is not approved it replaces nothing (a replacement is
a rejection) and says so.

`fin recast contracts <co> [<file> --reading <csv>]` loads Claude's reading of contracts (CSV columns `counterparty`, `start`,
`end`, `page`, optional `party_kind`, `invoice_no`, `value` and the terms E864 names; the counterparty is the register's token,
found by the invoice number; `read_by`; E864, E865) as evidence named beside an undated
line; it never drives the schedule. Vendor contracts and contract terms: [fdd.md](fdd.md#contracts-sampling-and-walkthroughs).

## Customer, product and sector analytics

Views on the latest engagement's loaded sales register lines by engagement period, for `fin sql`, `fin analytics`,
the reports and the databook. Money is exact, shares are fractions; core, pass-through and
non-customer lines are separate segments; retention, cohorts and price/volume/mix are core and annual only (never the
stub). Every table prints its basis, the rules it read with their value and source, the evidence class of a figure
not confirmed, `n/a` for a missing figure (never 0) and customers as tokens. `fin analytics` refuses with E869 when
neither a sales register nor a fixed-asset register is loaded.

- **Customers**: `customer_revenue` (revenue, `share` of all revenue of the period, `segment_share`, and one rank per
  period), `customer_concentration` (top 1, 5, 10, 20, 100 and 300 per segment, and segment `total`: every segment's
  revenue as the base, non-customers never ranked; with a confirmed group also `group_top1_share`, 5 and 10, which
  count it as one, as `fin claims` does),
  `customer_cohorts` (the first year includes every earlier customer, as no earlier register is read),
  `sector_mix` (confirmed sector, else `unmapped`), `top_customer_trail` (each year's top customers, the rule
  `top_customers`, with their rank in every year, marked `new` or `lapsed`) and `customer_profile()` (customers and
  revenue by `size_bands`, tenure, product lines per customer and the cross-sell share, invoice location).
- **Customer mapping** (optional: `fin status` counts sectors and revenue classes as waiting only once proposed): a registers load adds customers as pending; Claude proposes sectors (`fin map customers`;
  `--from-master` takes the industry a loaded customer master prints, but for a customer it gives two), the user decides (`fin review ... --customers [--sector]`, E868). A register "customer" that is not one (a rebate
  booked as a sale) is marked with `--non-customer` and left out of
  retention, cohorts, price/volume/mix and the customer count.
- **Duplicates and groups**: `fin customers duplicates <co>` proposes merging customers whose real names match after
  case, punctuation and legal-form words (Pvt, Ltd, LLP, ...) are ignored, or that share a customer id or a
  GSTIN (in the registers, or a loaded customer master); only tokens
  and the reason are printed (`fin customers key <co>` writes the names, register ids and proposed merges to
  `exports/<co>/customer_key.xlsx` for the user to open). A placeholder id ("NA", "0", "-") is not an id. `fin customers
  group <co> <file.json>` stores Claude's proposed parent per customer,
  masked at once (`GROUP-0001`). The user decides both (`fin review ... --merges|--groups`, Mappings; E880); a
  rejected pair is not proposed again, and rejecting a confirmed merge undoes it. A confirmed merge counts one
  customer in every view while each line keeps the token it was filed under; `group_concentration` counts a
  confirmed group as one. While a merge waits, `fin analytics` shows the concentration with it applied beside, as an
  inference.
- **Revenue classes**: Claude proposes each product's class (`fin map products`: `own_service`, `resale`,
  `hardware`, `one_time`, `incentive`, `manufactured`: goods the company makes, not recurring, no purchase expected; stored as `one_time` with `own_goods`),
  for one product, a listed `group`, a name `pattern` (`Gear*`; `*`: all) or a `stock_group`, and whether it is recurring (`recurring`: true or false; a resold subscription
  is `resale` and recurring), the user decides (`fin review ... --products [--class] [--recurring|--not-recurring]`,
  E877). `revenue_by_class` gives revenue, share and growth per class, recurring and not; a proposed class counts but
  is flagged provisional.
- **Run-rate**: `run_rate()` annualises, at each period end and the stub end, the core recurring lines whose service
  dates (contract dates where a line has none) cover the date and that were billed within `late_billing_months` after
  it: amount x 12 / months of the term. A line with no dates, a term under 28 days, or only the dates of a contract
  billed in parts is left out, and the share left out is shown. A date is settled once the register runs that many
  months past it. The table is left out for a company with no recurring product and no dated line.
- **Retention**: `retention_by_basis` gives net, gross and logo retention. The headline is basis `run_rate`: the
  run-rate at one year end against the year before. A date that is not settled is shown with the note "provisional:
  invoices up to <date> not loaded" (as in `run_rate()` and `retention_bridge()`): until they are, renewals read
  as lost, while a service billed at most quarterly runs on from its last bill for one more term. The others, `customer`, `recurring`, `customer_product`,
  `product_line` and `size_band`, add up a year's invoices and are labelled "by invoice year"; `customer` is the one
  to read when there is no run-rate (goods, or services with no dates).
  `retention_bridge()`, on `run_rate` and on `invoice_year`: prior revenue, lost customers (with what
  was billed within `late_billing_months` after the year end), contraction by cause (product dropped, volume, price,
  unexplained where a line has no quantity and rate, never split by guess), expansion, returning and new customers,
  current revenue, and the customers whose year is a net credit, which ties it to core revenue.
- **Price, volume and mix**: `product_revenue`, `product_pvm` and `product_pvm_summary` for products with a quantity
  and rate (continuing, new, discontinued). A recurring product is priced per unit-year (quantity x term), so a
  shorter term is volume, not a price cut. The summary's change is the change in core revenue, with what is not
  priced (no quantity or rate, credit and debit notes: their units are the invoice's) as its own column; the mix is per product only, as it adds to nil.
- **Named margins**: revenue less materials is never called gross margin. `margin_by` gives per year, segment and
  product line the sales matched to purchases by Purchase Id, their cost, the transaction margin and the coverage
  (empty, never 0, when nothing matched). `margin_bridge` sets the transaction margin, the ledger material margin, the
  gross margin as the statements define it (revenue less cost of materials, purchases of stock-in-trade and the
  change in inventories; empty when neither cost is stated) and reported EBITDA, each with its source and class.
- **Half-years and the stub**: sales are recognised by month under the engagement's `revenue_timing`.
  `register_halves` adds them up per fiscal half with growth on the same half a year before (none, "not comparable",
  when that half is in the register's first year (the year before has no sales lines, or under a tenth of its revenue)
  and more than 1% of this half was billed in an earlier year: the
  same is missing from the first); `halves_vs_year` sets
  the halves against the year's revenue by invoice period. `stub_vs_prior` sets the stub's months against the same
  months a year before, as billed and as recast, labelled unaudited management accounts and never annualised; months the registers do not
  cover are "not comparable" and have no figure.

## Quality of earnings: working capital and the report

- **Working capital accounts**: receivables, inventories, other current assets (with current loans and other financial
  assets), trade payables, other current liabilities (with other financial liabilities and short-term provisions).
  An account named in `nwc_accounts` brings the dictionary's accounts under it (inventories: raw materials, work in
  progress, finished goods, stores and spares; view `account_parts`) unless the rule names them itself.
  Cash, investments, borrowings, leases and tax are not in it, nor is a ledger whose net debt class is cash, debt or
  debt_like: it counts once, in net debt, and is named (`in_net_debt`, and the reason in the monthly view).
- **Year end** (`nwc_year_end`, with each ledger in `nwc_year_end_lines`): one row per loaded trial balance of the
  latest engagement, the stub included (basis unaudited), balances as the statements show them, net = assets -
  liabilities, with the count of unmapped ledgers. A component with no ledger confirmed to its accounts is missing
  (NULL, never 0; a confirmed ledger with a nil balance is 0): the net is then missing too, and
  `missing_components` names what it lacks. A component is not missing when the period's balance sheet shows nothing
  for it and has no unmapped line: the net is computed without it.
- **Monthly** (`nwc_monthly`): a working capital ledger of a Ledger Vouchers period is included only when the previous
  period's trial balance is loaded ("no previous trial balance": an opening is never inferred) and its latest
  `gl_vs_tb` movement equals the trial balance; otherwise it is excluded with the reason. The value is opening plus
  cumulative movement at each month end, with the counts included and excluded. `nwc_series` joins year-end and
  month-end rows.
- **The report** (`fin report <co>`, [product.md](product.md#reports)) shows the latest engagement beside the statements:
  its figures are `{{figure:<name>:<period>}}` references (adjusted EBITDA and margins, other income, core and
  pass-through revenue, the walk, working capital and its components, the recast's revenue effect; an annual period or
  the stub; E874 otherwise). A net working capital that lacks a component says so as the table does
  ("n/a (no ledger for inventories)"). Proposed adjustments are marked not applied, an adjustment shows its evidence
  status, and the stub is labelled unaudited management accounts. [development.md](development.md#the-report).
- **Quality of earnings checks** (`fin fdd checks <co> [--json]`, the report's "Quality of earnings checks";
  listed, no severity): receivables open more than `stale_receivable_years` (default 3) at each
  year end (the receivables ageing), beside the confirmed provision (unknown, never 0, without a
  provision ledger); a single income voucher at or above the query threshold that is more than half its ledger's year
  (one-off income); expense ledgers with a general name (sundry, miscellaneous, other, general) at or above the
  threshold; cash conversion (`ebitda_to_cash`) below `cash_conversion_note` (default 0.70); receivable, inventory
  and payable days ("not known" when missing). Each rule's value is shown with its source.

## Query export and answers

- `fin query export <co> [--brief]` writes the open engagement's approved queries to `exports/<company>/<run_id>/`:
  `queries.xlsx` (a Summary; a `Q<id>` sheet per issue with its lines and the count and value of each kind of
  difference; `S<n> <sheet>` copies of the cited source sheets from the archive with the lines' rows highlighted and the
  query named beside them) and `email.txt` (a draft covering email), or with `--brief` a one-to-two-page
  `query-<id>.docx` per issue. Each line gives the party, the date, what differs in
  plain words ("only in the bank") and each side's figure under the side's name; a query whose lines differ in several
  ways shows each kind's total and no single amount. Under a total of small differences come the lines it adds up, with
  their sources, read from its run when the export is made and not counted again. With the gates off,
  the Summary sheet and the email say so.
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
row with no name or code is left out, and a date or amount that cannot be read is stored blank, each a finding, as is
a file with no employee row below the header; rows named Total are skipped. `payroll_vs_gl` never
reads an empty snapshot as a payroll of 0: with no employee row the line is `not_reconciled`.

fin cannot know the unit, so it warns when the median gross salary or CTC is under the playbook rule
`payroll_monthly_below` (Rs 1,50,000 by default; the warning names the rule and its source), at load, in
`confirm-unit` and in G1. A salary column whose own header says annual or monthly is quoted in the question.
`fin payroll confirm-unit <co> <file>... --annual|--monthly|--months <n>` records the user's
answer (one per file, replaced by a later answer; E820 with no loaded payroll file); `--months 6` says each amount is
the total of six months. G1 has one line per loaded payroll file: it passes on `annual`, and for the stub's file on the
total of the stub's months; else it fails. fin never converts amounts.

`fin payroll headcount <co>` gives per snapshot date the employees on roll, in total
and by the function the playbook rule `headcount_function` names (department or vertical), beside the stated headcount
management figures; the ten highest CTCs as tokens with their share of the snapshot's CTC (with the snapshot's
confirmed unit, or "unit not confirmed"); and attrition, leavers over average headcount. Leavers are those with a
resign date in the period plus those on roll in the previous period's snapshot who are not on roll now. With no
listed leaver and no earlier snapshot, or a blank joining date, attrition is not derivable and says why (never 0).
E840 when no payroll file is loaded.

## Bank statements

`fin ingest <co> <file> --kind bank [--profile]` loads one Excel or PDF statement for the open engagement. Profiles
(`bank_icici`, `bank_sbi`, `bank_axis`, `bank_hdfc`) give the table's columns, the bank, a default currency and header patterns for
the account, currency, opening and closing balance; INR and USD accounts read alike, money in the account's own
currency. Each statement keeps bank, account, currency, period, opening and closing balance with where each came from,
totals, whether it ties, the reader and the parse; each line keeps sheet or page, row, date, remarks and reference as
filed, debit, credit and balance.

The bank is the one the statement's top lines name, else the profile's: one layout may serve several banks. The
balance of an overdraft or loan printed as the amount owed ties only as a negative balance: it is stored so, and the
load says so.

- A PDF is read once by the chosen `[pdf] parser`; its tables and text are saved as
  `cache/bank/<company>/<sha256>.json` (account numbers as tokens) and the profile reads the saved parse (a table with
  the profile's header starts the transactions, a headerless table of the same width continues them). Ingesting the
  same bytes again, or after a failed load, never calls the parser. A saved parse holding a token the company does not
  know is E818. `fin delete` removes the folder. LlamaParse's key and failures are E206.
- **The account number is masked**: stored once in `mask_values`, and statements, lines, findings, output, logs, saved
  parses, exports and reports carry `ACCT-0001`; the same number gets the same token in every file, so one account's
  statements still chain. A known account number in remarks or reference (a transfer between the company's own
  accounts) is its token too, also in lines loaded earlier; where a statement gives only its last digits, those are
  replaced only where a text prints them as an account ("a/c 0099", "XXXX0099"), never in an invoice or asset code. A statement no profile reads (E807) lists its title lines
  with every run of nine or more digits shown as "[number not shown]". A source file name that contains a stored
  account number is printed with its token in every report, export and flag list (owner, 2026-11-30), the query
  export included. Only `fin query export` writes the real number, in its lines and wording; the original file, the
  PDF and its evidence crops show it as filed.
- Each line is in the engagement period (or stub) of its own date, read from `fiscal_periods` when it is used (no
  period is stored on a bank line, so a redefined year moves none), so a statement across a year end splits; a line
  outside the engagement is in no period's matching; the file's period names the periods its dates fall in (`FY24-FY25`), and E808 only when none of its
  dates is in the engagement. A statement printed newest first reads the same. Bank files are never superseded; one
  with a loaded one's transactions again is held ([files that add up](#files-that-add-up)).
- A statement whose opening + credits - debits is not its closing balance is a finding (`bank_tie`, rows kept as
  filed); after every load, overlaps and gaps between one account's statements are findings (`bank_overlap`,
  `bank_balance_gap`). G1 needs every bank parse to tie (a `bank_tie` finding the user accepted counts); overlaps and
  gaps are listed, not blocking. E816-E818.

## Bank lines and the bank ledger

`fin reconcile <co> bank_vs_ledger [--period]` pairs each rupee statement line with an entry of the account's ledger in
the Ledger Vouchers: same amount and direction, in date order, at most the rule `fx_window_days` (default 7) apart, so
a cheque that clears days later is paired, in the next year too. What is left of a day is paired when both sides add up
to the same. Levels: `account` (net movement of both sides and how many lines agree), `bank` (a line or entry with no
other side: queried at or above the threshold) and `coverage` (days no statement covers, foreign-currency accounts,
bank ledgers with no statement; listed).

Which ledger is an account's: the rule `bank_ledgers` ("ACCT-0001=<ledger>; ...") when the user states it, else the
only one with the account's number, or its last digits, in its name, else the ledger confirmed to a bank or borrowings account that agrees with at least half of its lines, else the only one left.
An account with none of these is one line that asks the user.

## Bank matching

`fin reconcile <co> bank_vs_invoices [--period]` lists which bank credits (receipts) pay which sales invoices (a
register invoice's lines added up). It is a list to read, which gate G2 does not wait for. Its passes, in order:

1. `confirmed`: a match Claude proposed (`fin reconcile <co> match --propose <file.json>`) and the user confirmed
   (`fin review ... --matches`); confirmed matches that pay lines of one invoice are one group;
2. `reference`: the invoice number is in the receipt's reference or remarks (a number with no letter only when the
   customer or the amount agrees too); receipts and invoices naming each other form one group;
3. `party_amount_date`: the receipt names the customer and is the invoice's amount, at most the rule
   `match_window_days` (default 60; the credit terms `invoice_due_days` when longer) after it, the oldest first;
4. `party_oldest`: the receipt names the customer and is the sum of 2 to 6 of its open invoices next to each other by
   date, when only one such run adds up.

An amount agrees when, to a rupee per invoice, it is Amount in Rs plus the register's GST, or, when the register has
none, plus nothing or 5, 12, 18 or 28%; and less nothing or TDS of 0.1, 1, 2, 5 or 10% of Amount in Rs. A group that
needed a GST rate is a `gst` line and one that needed TDS a `tds` line: listed, not queried, and counted as received in
`customer_collections`. The GST is the sales line's IGST, CGST, SGST and Cess, read when the registers workbook has
those columns (profile `billing_registers_gst`); without them the note says so. A USD receipt is compared only with an
invoice in USD, by its own amount. There is one run per period with a bank statement: receipts in their date's period,
invoices in theirs, a matched group in its receipts' period; `as_of` is the period end.

- Lines at or above the threshold in rupees (`difference`, `left_only`, `right_only`, `fx`, and a foreign line with no
  rupee value) can be raised as queries (levels `match`, `receipt`, `invoice`).
- A receipt the bank took back (an equal debit within `fx_window_days` with its reference or party) pays nothing: it is
  listed with the debit.
- An `fx` line compares the receipt's booked rupees (found on the customer's ledger in the Ledger Vouchers within
  the rule `fx_window_days` of the bank date at a rate within 10% of the invoice's; else the note `no booked value`
  naming the vouchers set aside) with the invoice's Amount in Rs.
- A foreign-currency invoice paid into a rupee account is taken as paid, not confirmed, when the rupees received are
  within `fx_rate_band` of its Amount in Rs: `matched` in the invoice's currency, with the rupee difference as an `fx`
  line; further off it is a `difference` in rupees.
- An unmatched invoice not past the credit terms (`invoice_due_days`) at the period end is not yet due, listed.
- `customer_collections`: per period and customer: invoiced (before GST, the register total for the period), received
  (its invoices matched in full, or as a `gst` or `tds` line, by a receipt on or before the period end), partly paid
  (in a group whose receipts differ from them), `on_account_inr` (the period's receipts that name the customer and
  match no invoice), collection days (received invoices only), and open with its overdue ageing, with GST, as in the
  receivables ageing ([fdd.md](fdd.md)). Received is empty in a period with no bank receipts.

Views to query, with no command: `bank_borrowings` (owed at the end, daily average and peak per account and period, over
the days the statements cover), `payments_after_year_end` (paid to each vendor in the 15 days before and after),
`vendor_prices` (a vendor's items at the other vendors' rates; per item, with the same `difference`,
`related_party_pricing`), `gst_credit_by_supplier` (booked invoices not in GSTR-2B, for the months whose return is
loaded; from supplier totals, what is booked above them; a period with no 2B is one row whose `note` says it is not
known), and `stock_age` (closing stock held since before the period, first in first out, when the file gives the inward
quantity; the file's own value over one and two years and last issue date when its profile maps them; else blank).
Their `note` says what is not covered or not known.

`fin reconcile <co> bank_vs_tb` compares each INR account's closing balance on a period's last day with its own ledger
in the trial balance, one line per account: the ledger bank_vs_ledger pairs it with, else the one the rule
`bank_ledgers` or the account number in its name gives, else the only one with that balance, else the only one left. An
overdraft or a loan is compared with its borrowings ledger, owed amounts negative. An account with no ledger asks the
user. A bank ledger with a balance at or above the threshold and no statement ending that day is a line that needs a
query. Cash in hand, deposits, smaller balances, borrowings with no statement and the ledger known to be a
foreign-currency account's are named, not compared or queried. With no ledger of the trial balance confirmed to cash or bank the books side is unknown: the line is
`not_reconciled`, with no difference and no query.

**Credit terms are a playbook rule**: `invoice_due_days` defaults to 90; `fin playbook add --scope <co> --rule
invoice_due_days --value 120 --words "<the user's words>"` states other terms for the engagement (`--scope all` for
every company; a later change adds `--replaces <entry>`). Each bank_vs_invoices run stores the due days
in its input hash, so a change makes the run stale. E854-E855.

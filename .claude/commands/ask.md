---
description: Answer a question about a company's figures, customers, ledgers or operations, with sources
argument-hint: <company> <question>
---

Answer with `fin`: $ARGUMENTS

1. Find the view, then write one SELECT. `uv run fin schema <company>` is a page: every view, what it answers and its
   columns (`--table <view>`: types and an example). Read it once; don't probe with `limit 1`. Amounts are rupees, but bank
   lines are in the account's `currency`: never add two; a ratio is a fraction.

   | The question | Read |
   | --- | --- |
   | Statement lines (revenue, employee cost, borrowings) | `current_facts` (account, period, scope, value); accounts: `fin map accounts --statement <s>` |
   | Margins, growth, returns, days, cover, net debt/EBITDA | `metrics` (metric, period, scope, value, note); names: `metric_definitions` |
   | One ledger or a group (rent, freight, legal) | `trial_balance_current`; postings: `ledger_entries_current` |
   | Top customers, concentration, retention | `customer_revenue` (`share` of all revenue), `customer_concentration` (segment `total`: all sales; there is only `core` when every sale is core; `group_top1_share` counts a confirmed group as one: name both), `retention_by_basis` (slice `''`: the whole) |
   | Products; recurring share | `product_revenue`, `revenue_by_class` |
   | Monthly sales, a spike | `sales_lines`, by month of `invoice_date` |
   | Vendors, purchases | `register_lines_current` where kind = 'purchase' |
   | A vendor dearer than others for the same items | `vendor_prices` (also shows a vendor not disclosed as related); by item: `related_party_pricing` |
   | Vendor payments held over the year end | `payments_after_year_end` (15 days each side) |
   | GST credit not in GSTR-2B | `gst_credit_by_supplier` (`note` says when no 2B is loaded: not known, not nil) |
   | Old stock | `stock_age` (`aged_over_1_year`, `aged_over_2_years` as the company ages it; `value_from_before`: held since before the period; `note` says when neither is known) |
   | The part year now running (`fin status` names its period, such as `FY26-H1`) | `stub_figures` (unaudited; never annualise); `current_facts` and `metrics` have it only when its provisional statements are loaded; growth, billed and recast: `fin analytics <company> stub_vs_prior` |
   | Net debt, working capital | `net_debt` (with debt-like items; the metric `net_debt` has none), `nwc_year_end` |
   | Average and peak bank borrowing in the year | `bank_borrowings` (check `covered_from`, `covered_to`) |
   | Overdue receivables, ageing | `receivable_provision` (with the balance sheet and the difference); by customer `customer_collections`; by invoice `receivable_open_lines` |
   | Headcount, top pay | `headcount`, `top_earners` |
   | Adjusted EBITDA | `adjusted_ebitda`, `ebitda_bridge` |
   | Related parties | `related_party_transactions`; empty may mean no disclosures loaded: say so |
   | Bank lines | `bank_lines_current` |
   | Did EBITDA turn into cash | `ebitda_to_cash` |
   | A year another document changed (restated, provisional against audited) | `document_differences` (`value`: the later document's) |
   | Do two sources agree (register, GST, 26AS, bank, stock, payables) | `fin discrepancies <company>` (counts and amounts per comparison; `--name <comparison>`: its rows); also `fin findings list <company>` |
   | Price and volume, halves, assets bought, retention bridge | `fin analytics <company> <table>`; the tables: without a name |
   | What management says; what was asked for and is missing | `fin claims list <company>`, `fin requests list <company>` |
   | Any other file (ageing, stock, assets, GST, payroll, production, MSME) | `fin schema <company> --table plain`: tables and columns, then `plain.<table>` |
   | Why a metric has this value | `fin audit <company> <metric> <period>` |

   - Filter on `period` (`FY25`, `FY26-Q1`, `FY26-H1`), never on `fiscal_year` alone; compare like periods. Never mix
     `standalone` and `consolidated`, nor add `segment` values together (`core` is the business's own revenue).
   - Use a metric when there is one; don't recompute it. All sums and ratios in the SQL.
   - For a statement figure select `fact_id` (or `fact_ids`; for a metric join `metric_inputs USING (period, scope,
     metric)`) so the evidence page has each source; a register or ledger view has its file and row instead.
   - The output is a table; a value the same in every row is said once, above it. `source` is the file's number (listed
     below), sheet!cell, and "unconfirmed" or who read it. A cut list says so: total it in the SQL.
   - Zero rows: check the name and the period (`SELECT DISTINCT`) before saying the data is missing.
2. `uv run fin sql <company> --question "<question>" --sql "<sql>" --evidence`. On an error report the code and run_id.
3. Reply with:
   - **Answer**: one or two sentences.
   - **Calculation**: in words, when there is one.
   - **Source**: a table of account, period, scope, value, file, sheet!cell or page (`fact_sources`: `source_file`,
     `source_ref`, printed as `source`); for a register or ledger, the file and the number of lines. Say "(read by Claude)" or the add-on
     when `source_read_by` is not fin.
   - **SQL** in a code block, and the evidence path.
   - **Flags**: everything in the output's `flags` (held documents, accepted findings, a raw table that counts replaced
     files), unconfirmed mappings, a metric's `note`, missing inputs; or "none".

A ratio the user will want again: offer `fin metric propose <name> "<accounts and metrics, e.g. cfo / revenue>"`
(`--help` for its options); the user confirms it.
